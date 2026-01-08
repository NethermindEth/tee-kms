//! Peer Gossip Protocol
//!
//! Implements peer discovery via gossip with TEE-backed authentication.
//! Advertisements include a TDX/SEV-SNP quote that binds the advertised
//! addresses to the TEE instance.
//!
//! # Security Model
//!
//! Each advertisement contains TEE evidence with:
//! - `REPORTDATA[0:32]` = `SHA256(raft_address || api_address)` - binds addresses
//! - `REPORTDATA[32:64]` = `instance_id` - binds identity
//!
//! This ensures:
//! 1. Only real TEE instances can create valid advertisements
//! 2. Advertisements cannot be replayed with different addresses
//! 3. The certificate chain traces back to Intel/AMD root of trust
//!
//! # Trust Flow
//!
//! ```text
//! POST /advertise
//!    │
//!    ▼
//! Parse quote (no crypto) ──► Extract instance_id
//!    │
//!    ▼
//! Verify DCAP/VCEK signature ──► Confirms TEE authenticity
//!    │
//!    ▼
//! Verify REPORTDATA binding ──► Confirms address ownership
//!    │
//!    ▼
//! Add to cache (trusted discovery)
//! ```

use crate::trusted_peers::TrustedPeerRegistry;
use peer_registry::types::{node_id_to_ip, BootstrapNode, NodeId};
use peer_registry::Tee;
use peer_registry::{
    detect_tee_type, is_tee_available, MeasurementRegistryClient, SnpReport, TdxQuote,
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tokio::sync::RwLock;
use tracing::{debug, error, info, warn};

// ============================================================================
// Peer Advertisement Types
// ============================================================================

/// Peer advertisement for gossip protocol.
///
/// Contains discovery metadata for a node, authenticated by TEE evidence.
/// The evidence binds the advertised addresses to the TEE instance.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PeerAdvertisement {
    /// Node ID (derived from IP address)
    pub node_id: NodeId,

    /// RAFT address (IP:port for RAFT RPC)
    pub raft_address: SocketAddr,

    /// API address (IP:port for Guardian API)
    pub api_address: SocketAddr,

    /// Measurement hash (SHA256 of RTMRs) - for quick pre-filtering
    pub measurement_hash: String,

    /// Instance ID (hex-encoded 32 bytes) - from REPORTDATA[32:64] (TDX) or REPORT_ID (SNP)
    pub instance_id: String,

    /// Unix timestamp of advertisement creation
    pub timestamp: u64,

    /// TEE evidence (base64-encoded TDX quote or SEV-SNP report)
    ///
    /// The evidence REPORTDATA contains:
    /// - `[0:32]` = SHA256(raft_address || api_address)
    /// - `[32:64]` = instance_id
    ///
    /// Empty string indicates non-TEE mode (development only).
    #[serde(default)]
    pub evidence: String,
}

impl PeerAdvertisement {
    /// Create a peer advertisement with TEE evidence.
    pub fn new(
        node_id: NodeId,
        raft_address: SocketAddr,
        api_address: SocketAddr,
        measurement_hash: String,
        instance_id: String,
        evidence: String,
    ) -> Self {
        let timestamp = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs();

        Self {
            node_id,
            raft_address,
            api_address,
            measurement_hash,
            instance_id,
            timestamp,
            evidence,
        }
    }

    /// Compute the address binding hash for REPORTDATA[0:32].
    ///
    /// This binds the advertisement to specific network addresses,
    /// preventing replay attacks with different addresses.
    #[must_use]
    pub fn compute_address_binding(raft: &SocketAddr, api: &SocketAddr) -> [u8; 32] {
        let mut hasher = Sha256::new();
        hasher.update(raft.to_string().as_bytes());
        hasher.update(api.to_string().as_bytes());
        hasher.finalize().into()
    }

    /// Validate advertisement format (basic checks, no crypto).
    ///
    /// Checks:
    /// - instance_id is valid hex (64 chars = 32 bytes)
    /// - measurement_hash is valid hex (64 chars = 32 bytes)
    /// - timestamp is not in the future
    pub fn validate_format(&self) -> Result<(), String> {
        // Validate instance_id format
        if self.instance_id.len() != 64 {
            return Err(format!(
                "Invalid instance_id length: {} (expected 64 hex chars)",
                self.instance_id.len()
            ));
        }
        hex::decode(&self.instance_id).map_err(|e| format!("Invalid instance_id hex: {}", e))?;

        // Validate measurement_hash format
        if self.measurement_hash.len() != 64 {
            return Err(format!(
                "Invalid measurement_hash length: {} (expected 64 hex chars)",
                self.measurement_hash.len()
            ));
        }
        hex::decode(&self.measurement_hash)
            .map_err(|e| format!("Invalid measurement_hash hex: {}", e))?;

        // Check timestamp not in future (with 5 minute tolerance)
        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs();
        if self.timestamp > now + 300 {
            return Err("Advertisement timestamp is in the future".to_string());
        }

        Ok(())
    }

    /// Verify TEE evidence and address binding.
    ///
    /// This verifies:
    /// 1. The quote/report has a valid DCAP/VCEK signature (proves TEE)
    /// 2. REPORTDATA[0:32] matches SHA256(raft_address || api_address)
    /// 3. REPORTDATA[32:64] matches the claimed instance_id
    ///
    /// Does NOT verify measurements - that's done during full attestation.
    pub async fn verify_evidence(&self) -> Result<(), String> {
        // Skip verification if no evidence (non-TEE development mode)
        if self.evidence.is_empty() {
            warn!(
                node_id = self.node_id,
                "Advertisement has no TEE evidence - accepting in non-TEE mode"
            );
            return Ok(());
        }

        // Decode evidence to detect TEE type
        let evidence_bytes =
            base64::Engine::decode(&base64::engine::general_purpose::STANDARD, &self.evidence)
                .map_err(|e| format!("Invalid evidence base64: {e}"))?;

        let evidence_json: serde_json::Value = serde_json::from_slice(&evidence_bytes)
            .map_err(|e| format!("Invalid evidence JSON: {e}"))?;

        let tee = detect_tee_type(&evidence_json)
            .ok_or_else(|| "Cannot detect TEE type from evidence".to_string())?;

        // Compute expected address binding
        let expected_binding = Self::compute_address_binding(&self.raft_address, &self.api_address);

        // Decode expected instance_id
        let expected_instance_id: [u8; 32] = hex::decode(&self.instance_id)
            .map_err(|e| format!("Invalid instance_id hex: {e}"))?
            .try_into()
            .map_err(|_| "Instance ID must be 32 bytes")?;

        // Verify based on TEE type
        match tee {
            Tee::Tdx => {
                let quote = TdxQuote::from_json(evidence_json)
                    .map_err(|e| format!("Failed to parse TDX quote: {e}"))?;

                // Verify DCAP signature chain
                let verified = quote
                    .verify_signature()
                    .await
                    .map_err(|e| format!("TDX signature verification failed: {e}"))?;

                // Verify address binding (REPORTDATA[0:32])
                verified
                    .verify_report_data(&expected_binding)
                    .map_err(|e| format!("Address binding mismatch: {e}"))?;

                // Verify instance_id (REPORTDATA[32:64])
                let actual_instance_id = verified.instance_id();
                if actual_instance_id.as_bytes() != &expected_instance_id {
                    return Err(format!(
                        "Instance ID mismatch: expected {}, got {}",
                        self.instance_id,
                        actual_instance_id.to_hex()
                    ));
                }

                debug!(
                    node_id = self.node_id,
                    instance_id = %actual_instance_id.short(),
                    "TDX advertisement verified"
                );
            }
            Tee::Snp => {
                let report = SnpReport::from_json(evidence_json)
                    .map_err(|e| format!("Failed to parse SEV-SNP report: {e}"))?;

                // Verify VCEK/VLEK signature chain
                let verified = report
                    .verify_signature()
                    .await
                    .map_err(|e| format!("SEV-SNP signature verification failed: {e}"))?;

                // Verify address binding (REPORT_DATA[0:32])
                verified
                    .verify_report_data(&expected_binding)
                    .map_err(|e| format!("Address binding mismatch: {e}"))?;

                // For SEV-SNP, instance_id comes from REPORT_ID, not REPORT_DATA[32:64]
                // Just verify the claimed instance_id matches what's in the report
                let actual_instance_id = verified.instance_id();
                if actual_instance_id.as_bytes() != &expected_instance_id {
                    return Err(format!(
                        "Instance ID mismatch: expected {}, got {}",
                        self.instance_id,
                        actual_instance_id.to_hex()
                    ));
                }

                debug!(
                    node_id = self.node_id,
                    instance_id = %actual_instance_id.short(),
                    "SEV-SNP advertisement verified"
                );
            }
            _ => {
                return Err(format!("Unsupported TEE type: {tee:?}"));
            }
        }

        Ok(())
    }
}

/// Response to peer list request.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PeerListResponse {
    /// List of peer advertisements
    pub peers: Vec<PeerAdvertisement>,
}

/// Response to advertisement submission.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AdvertiseResponse {
    /// Whether the advertisement was accepted
    pub accepted: bool,
    /// Reason if not accepted
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
}

// ============================================================================
// Gossiped Peer Cache
// ============================================================================

/// Cache for peer advertisements received via gossip.
///
/// All advertisements in this cache have been TEE-verified (signature + binding).
/// The cache is merged with registry peers during attestation discovery.
#[derive(Clone)]
pub struct GossipedPeerCache {
    /// Cached peer advertisements (node_id -> (advertisement, received_at))
    peers: Arc<RwLock<HashMap<NodeId, (PeerAdvertisement, Instant)>>>,
}

impl GossipedPeerCache {
    /// Create new empty cache.
    pub fn new() -> Self {
        Self { peers: Arc::new(RwLock::new(HashMap::new())) }
    }

    /// Add a verified peer advertisement.
    ///
    /// Only updates if the new advertisement is newer than existing one.
    /// Caller must verify the advertisement before calling this.
    pub async fn add_verified(&self, ad: PeerAdvertisement) {
        let node_id = ad.node_id;
        let mut peers = self.peers.write().await;

        // Check if this is newer than existing advertisement
        if let Some((existing, _)) = peers.get(&node_id) {
            if existing.timestamp >= ad.timestamp {
                debug!(node_id = node_id, "Ignoring older/duplicate advertisement");
                return;
            }
        }

        peers.insert(node_id, (ad, Instant::now()));
        debug!(node_id = node_id, "Added verified peer to gossip cache");
    }

    /// Check if a node_id is already in the cache.
    pub async fn contains(&self, node_id: NodeId) -> bool {
        let peers = self.peers.read().await;
        peers.contains_key(&node_id)
    }

    /// Get all cached peers as `BootstrapNode` format (for `PeerAttestationManager`).
    pub async fn get_all(&self) -> Vec<BootstrapNode> {
        let peers = self.peers.read().await;
        peers
            .values()
            .filter_map(|(ad, _)| {
                // Extract IP from raft_address
                match ad.raft_address.ip() {
                    std::net::IpAddr::V4(ipv4) => Some(BootstrapNode {
                        ip_address: ipv4,
                        raft_port: ad.raft_address.port(),
                        api_port: ad.api_address.port(),
                    }),
                    _ => {
                        warn!(node_id = ad.node_id, "Skipping non-IPv4 peer in gossip cache");
                        None
                    }
                }
            })
            .collect()
    }

    /// Get specific peer advertisement.
    pub async fn get(&self, node_id: NodeId) -> Option<PeerAdvertisement> {
        let peers = self.peers.read().await;
        peers.get(&node_id).map(|(ad, _)| ad.clone())
    }

    /// Get all advertisements (for API endpoint).
    pub async fn get_all_advertisements(&self) -> Vec<PeerAdvertisement> {
        let peers = self.peers.read().await;
        peers.values().map(|(ad, _)| ad.clone()).collect()
    }

    /// Remove peer from cache.
    pub async fn remove(&self, node_id: NodeId) {
        let mut peers = self.peers.write().await;
        peers.remove(&node_id);
    }

    /// Count of cached peers.
    pub async fn count(&self) -> usize {
        let peers = self.peers.read().await;
        peers.len()
    }
}

impl Default for GossipedPeerCache {
    fn default() -> Self {
        Self::new()
    }
}

// ============================================================================
// Peer Gossip Manager
// ============================================================================

/// Configuration for gossip protocol.
#[derive(Debug, Clone)]
pub struct GossipConfig {
    /// Whether gossip is enabled
    pub enabled: bool,

    /// How often to pull peer lists from random trusted peer (seconds)
    pub pull_interval_secs: u64,

    /// Maximum peers to return in peer list response
    pub max_peers_per_message: usize,

    /// Maximum age of advertisements to accept (hours)
    pub max_advertisement_age_hours: u64,
}

impl Default for GossipConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            pull_interval_secs: 300, // 5 minutes
            max_peers_per_message: 50,
            max_advertisement_age_hours: 24,
        }
    }
}

/// Peer Gossip Manager.
///
/// Implements hybrid push-pull gossip with TEE-backed authentication:
/// - Pull: Periodically request peer lists from random trusted peers
/// - Push: Broadcast self-advertisement when cluster membership changes
/// - Initial: Advertise to all registry nodes on startup
///
/// All advertisements include TEE evidence binding addresses to the instance.
pub struct PeerGossipManager {
    node_id: NodeId,
    raft_address: SocketAddr,
    api_address: SocketAddr,
    measurement_hash: String,
    instance_id: String,
    /// Cached TEE evidence for our advertisements
    cached_evidence: String,
    gossip_cache: Arc<GossipedPeerCache>,
    config: GossipConfig,
    registry_client: MeasurementRegistryClient,
    namespace: String,
}

impl PeerGossipManager {
    /// Create new gossip manager with TEE evidence.
    ///
    /// Generates a TDX/SEV-SNP quote at startup binding our addresses.
    /// This quote is cached and included in all advertisements.
    ///
    /// # Arguments
    ///
    /// * `evidence` - Pre-generated TEE evidence, or empty string for non-TEE mode
    ///
    /// # Panics
    ///
    /// Panics if `TrustedPeerRegistry::init()` was not called first.
    pub fn new(
        node_id: NodeId,
        raft_address: SocketAddr,
        api_address: SocketAddr,
        measurement_hash: String,
        instance_id: String,
        evidence: String,
        gossip_cache: Arc<GossipedPeerCache>,
        config: GossipConfig,
        registry_url: String,
        namespace: String,
    ) -> Self {
        // Verify singleton is initialized
        let _ = TrustedPeerRegistry::get();

        Self {
            node_id,
            raft_address,
            api_address,
            measurement_hash,
            instance_id,
            cached_evidence: evidence,
            gossip_cache,
            config,
            registry_client: MeasurementRegistryClient::new(registry_url),
            namespace,
        }
    }

    /// Advertise to all nodes from the measurement registry.
    ///
    /// Called on startup to announce this node's presence to the cluster.
    /// This triggers wake-up signals on receiving nodes, enabling fast mutual attestation.
    pub async fn initial_advertise(&self) {
        info!("Sending initial advertisement to all registry nodes");

        // Get all nodes from registry
        let registry_nodes = match self.registry_client.get_nodes(&self.namespace).await {
            Ok(nodes) => nodes,
            Err(e) => {
                error!("Failed to query measurement registry for initial advertise: {}", e);
                return;
            }
        };

        if registry_nodes.is_empty() {
            warn!("No nodes in registry for initial advertisement");
            return;
        }

        // Create self-advertisement
        let ad = self.create_advertisement();

        info!(
            node_count = registry_nodes.len(),
            has_evidence = !ad.evidence.is_empty(),
            "Broadcasting initial advertisement to registry nodes"
        );

        // Send to all registry nodes (except self)
        for node in registry_nodes {
            let peer_node_id = peer_registry::types::ip_to_node_id(&node.ip_address);
            if peer_node_id == self.node_id {
                continue;
            }

            self.send_advertisement_to_addr(node.ip_address, node.api_port, ad.clone()).await;
        }
    }

    /// Run gossip manager forever (pull loop).
    pub async fn run(self) -> ! {
        info!("Peer gossip manager started (pull every {}s)", self.config.pull_interval_secs);

        loop {
            // Pull peer list from random trusted peer
            self.pull_peer_list().await;

            tokio::time::sleep(Duration::from_secs(self.config.pull_interval_secs)).await;
        }
    }

    /// Pull peer list from a random trusted peer.
    async fn pull_peer_list(&self) {
        let trusted_nodes = TrustedPeerRegistry::get().get_trusted_nodes().await;

        if trusted_nodes.is_empty() {
            debug!("No trusted peers to pull from");
            return;
        }

        // Pick random trusted peer (ensure rng is dropped before any await)
        let random_peer = {
            use rand::seq::SliceRandom;
            let mut rng = rand::thread_rng();
            let Some(&peer) = trusted_nodes.choose(&mut rng) else {
                return;
            };
            peer
        };

        // Skip self
        if random_peer == self.node_id {
            return;
        }

        debug!(peer = random_peer, "Pulling peer list from trusted peer");

        let peer_ip = node_id_to_ip(random_peer);

        // Get API port for this peer
        let api_port = TrustedPeerRegistry::get()
            .get_api_addr(random_peer)
            .await
            .map(|addr| addr.port())
            .unwrap_or(common::config::ATTESTATION_SERVICE_PORT);

        // Request peer list via Guardian Node API
        let url = format!("http://{}:{}/guardian_node/peers", peer_ip, api_port);

        let client =
            reqwest::Client::builder().timeout(Duration::from_secs(10)).build().unwrap_or_default();

        match client.get(&url).send().await {
            Ok(response) => {
                if response.status().is_success() {
                    match response.json::<PeerListResponse>().await {
                        Ok(peer_list) => {
                            info!(
                                peer_count = peer_list.peers.len(),
                                "Received peer advertisements"
                            );

                            // Validate and add to cache
                            for ad in peer_list.peers {
                                if let Err(e) = self.validate_and_add_advertisement(ad).await {
                                    debug!("Rejected advertisement: {}", e);
                                }
                            }
                        }
                        Err(e) => warn!("Failed to parse peer list: {}", e),
                    }
                }
            }
            Err(e) => debug!("Failed to pull peer list: {}", e),
        }
    }

    /// Validate advertisement and add to cache.
    ///
    /// Performs:
    /// 1. Format validation
    /// 2. Age check
    /// 3. TEE evidence verification (signature + address binding)
    pub async fn validate_and_add_advertisement(
        &self,
        ad: PeerAdvertisement,
    ) -> Result<(), String> {
        // 1. Validate format
        ad.validate_format()?;

        // 2. Check timestamp not too old
        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs();
        let age_hours = (now.saturating_sub(ad.timestamp)) / 3600;

        if age_hours > self.config.max_advertisement_age_hours {
            return Err(format!("Advertisement too old: {} hours", age_hours));
        }

        // 3. Skip self
        if ad.node_id == self.node_id {
            return Ok(());
        }

        // 4. Skip if already in cache (avoid re-verification overhead)
        if self.gossip_cache.contains(ad.node_id).await {
            // Check if incoming is newer
            if let Some(existing) = self.gossip_cache.get(ad.node_id).await {
                if existing.timestamp >= ad.timestamp {
                    return Ok(()); // Already have this or newer
                }
            }
        }

        // 5. Verify TEE evidence (signature + address binding)
        ad.verify_evidence().await?;

        // 6. Add to cache
        self.gossip_cache.add_verified(ad).await;

        Ok(())
    }

    /// Push advertisement to all trusted peers (called on cluster changes).
    pub async fn push_advertisement(&self) {
        let trusted_nodes = TrustedPeerRegistry::get().get_trusted_nodes().await;

        if trusted_nodes.is_empty() {
            return;
        }

        let ad = self.create_advertisement();

        info!(peer_count = trusted_nodes.len(), "Broadcasting advertisement to trusted peers");

        // Broadcast to all trusted peers
        for peer_id in trusted_nodes {
            if peer_id == self.node_id {
                continue;
            }

            self.send_advertisement_to_peer(peer_id, ad.clone()).await;
        }
    }

    /// Create a self-advertisement with cached TEE evidence.
    fn create_advertisement(&self) -> PeerAdvertisement {
        PeerAdvertisement::new(
            self.node_id,
            self.raft_address,
            self.api_address,
            self.measurement_hash.clone(),
            self.instance_id.clone(),
            self.cached_evidence.clone(),
        )
    }

    /// Send advertisement to a trusted peer (by node_id).
    async fn send_advertisement_to_peer(&self, peer_id: NodeId, ad: PeerAdvertisement) {
        let peer_ip = node_id_to_ip(peer_id);

        // Get API port for this peer
        let api_port = TrustedPeerRegistry::get()
            .get_api_addr(peer_id)
            .await
            .map(|addr| addr.port())
            .unwrap_or(common::config::ATTESTATION_SERVICE_PORT);

        self.send_advertisement_to_addr(peer_ip, api_port, ad).await;
    }

    /// Send advertisement to a specific address.
    async fn send_advertisement_to_addr(
        &self,
        ip: std::net::Ipv4Addr,
        port: u16,
        ad: PeerAdvertisement,
    ) {
        let url = format!("http://{}:{}/guardian_node/advertise", ip, port);

        let client =
            reqwest::Client::builder().timeout(Duration::from_secs(5)).build().unwrap_or_default();

        match client.post(&url).json(&ad).send().await {
            Ok(response) => {
                if response.status().is_success() {
                    debug!(peer_ip = %ip, "Advertisement sent successfully");
                } else {
                    debug!(peer_ip = %ip, status = %response.status(), "Peer rejected advertisement");
                }
            }
            Err(e) => debug!(peer_ip = %ip, "Failed to send advertisement: {}", e),
        }
    }
}

// ============================================================================
// Evidence Generation Helper
// ============================================================================

/// Generate TEE evidence for gossip advertisements.
///
/// Creates a TDX quote or SEV-SNP report with:
/// - REPORTDATA[0:32] = SHA256(raft_address || api_address)
/// - REPORTDATA[32:64] = instance_id
///
/// Returns empty string if no TEE is available (development mode).
pub async fn generate_gossip_evidence(
    raft_address: &SocketAddr,
    api_address: &SocketAddr,
    instance_id: &str,
) -> Result<String, String> {
    // Check if TEE is available
    let tee = if is_tee_available(Tee::Tdx) {
        Tee::Tdx
    } else if is_tee_available(Tee::Snp) {
        Tee::Snp
    } else {
        warn!("No TEE available - gossip will operate in non-TEE mode");
        return Ok(String::new());
    };

    // Compute address binding
    let binding = PeerAdvertisement::compute_address_binding(raft_address, api_address);

    // Decode instance_id
    let instance_bytes =
        hex::decode(instance_id).map_err(|e| format!("Invalid instance_id hex: {e}"))?;

    if instance_bytes.len() != 32 {
        return Err("Instance ID must be 32 bytes".to_string());
    }

    // Build REPORTDATA
    let mut report_data = [0u8; 64];
    report_data[0..32].copy_from_slice(&binding);
    report_data[32..64].copy_from_slice(&instance_bytes);

    info!(
        tee = ?tee,
        binding_prefix = hex::encode(&binding[0..8]),
        "Generating gossip evidence"
    );

    // Generate evidence based on TEE type
    match tee {
        Tee::Tdx => {
            use attester::{tdx::TdxAttester, Attester};

            let attester = TdxAttester::default();
            let evidence = attester
                .get_evidence(report_data.to_vec())
                .await
                .map_err(|e| format!("Failed to generate TDX evidence: {e}"))?;

            let json = serde_json::to_vec(&evidence)
                .map_err(|e| format!("Failed to serialize evidence: {e}"))?;

            Ok(base64::Engine::encode(&base64::engine::general_purpose::STANDARD, &json))
        }
        Tee::Snp => {
            use attester::{snp::SnpAttester, Attester};

            let attester = SnpAttester::default();
            let evidence = attester
                .get_evidence(report_data.to_vec())
                .await
                .map_err(|e| format!("Failed to generate SEV-SNP evidence: {e}"))?;

            let json = serde_json::to_vec(&evidence)
                .map_err(|e| format!("Failed to serialize evidence: {e}"))?;

            Ok(base64::Engine::encode(&base64::engine::general_purpose::STANDARD, &json))
        }
        _ => Err(format!("Unsupported TEE type: {tee:?}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_compute_address_binding() {
        let raft: SocketAddr = "192.168.1.20:8444".parse().unwrap();
        let api: SocketAddr = "192.168.1.20:8443".parse().unwrap();

        let binding1 = PeerAdvertisement::compute_address_binding(&raft, &api);
        let binding2 = PeerAdvertisement::compute_address_binding(&raft, &api);

        // Deterministic
        assert_eq!(binding1, binding2);

        // Different addresses produce different binding
        let raft2: SocketAddr = "192.168.1.21:8444".parse().unwrap();
        let binding3 = PeerAdvertisement::compute_address_binding(&raft2, &api);
        assert_ne!(binding1, binding3);
    }

    #[test]
    fn test_peer_advertisement_validate_format() {
        let ad = PeerAdvertisement::new(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "a".repeat(64), // valid 32-byte hex
            "b".repeat(64), // valid 32-byte hex
            String::new(),  // no evidence
        );

        assert!(ad.validate_format().is_ok());
    }

    #[test]
    fn test_peer_advertisement_invalid_instance_id() {
        let ad = PeerAdvertisement::new(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "a".repeat(64),
            "short".to_string(), // too short
            String::new(),
        );

        assert!(ad.validate_format().is_err());
    }

    #[test]
    fn test_peer_advertisement_invalid_measurement_hash() {
        let ad = PeerAdvertisement::new(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "zzzz".to_string(), // invalid hex
            "b".repeat(64),
            String::new(),
        );

        assert!(ad.validate_format().is_err());
    }

    #[tokio::test]
    async fn test_gossip_cache_add_and_get() {
        let cache = GossipedPeerCache::new();

        let ad = PeerAdvertisement::new(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "a".repeat(64),
            "b".repeat(64),
            String::new(),
        );

        cache.add_verified(ad.clone()).await;

        let result = cache.get(123456).await;
        assert!(result.is_some());
        assert_eq!(result.unwrap().node_id, 123456);
    }

    #[tokio::test]
    async fn test_gossip_cache_newer_replaces_older() {
        let cache = GossipedPeerCache::new();

        // Create older advertisement
        let mut ad_old = PeerAdvertisement::new(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "a".repeat(64),
            "b".repeat(64),
            String::new(),
        );
        ad_old.timestamp = 1000;

        cache.add_verified(ad_old).await;

        // Create newer advertisement
        let mut ad_new = PeerAdvertisement::new(
            123456,
            "192.168.1.21:8444".parse().unwrap(),
            "192.168.1.21:8443".parse().unwrap(),
            "c".repeat(64),
            "d".repeat(64),
            String::new(),
        );
        ad_new.timestamp = 2000;

        cache.add_verified(ad_new).await;

        let result = cache.get(123456).await.unwrap();
        assert_eq!(result.measurement_hash, "c".repeat(64));
    }

    #[tokio::test]
    async fn test_gossip_cache_contains() {
        let cache = GossipedPeerCache::new();

        assert!(!cache.contains(123456).await);

        let ad = PeerAdvertisement::new(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "a".repeat(64),
            "b".repeat(64),
            String::new(),
        );

        cache.add_verified(ad).await;

        assert!(cache.contains(123456).await);
    }
}
