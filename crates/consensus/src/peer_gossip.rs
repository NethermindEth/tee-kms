//! Peer Gossip Protocol
//!
//! Implements peer discovery via gossip in addition to centralized registry.
//! Nodes can advertise themselves and exchange peer lists, enabling
//! dynamic cluster growth without manual registry updates.

use crate::attestation_hook::BootstrapNode;
use crate::trusted_peers::TrustedPeerRegistry;
use crate::types::NodeId;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tokio::sync::RwLock;
use tracing::{debug, error, info, warn};

// ============================================================================
// Peer Advertisement Types
// ============================================================================

/// Peer advertisement for gossip protocol
///
/// Nodes create and sign advertisements to prove they control the claimed identity.
/// Other nodes verify the signature before adding the peer to their cache.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PeerAdvertisement {
    /// Node ID (derived from IP)
    pub node_id: NodeId,

    /// RAFT address (IP:port for RAFT RPC)
    pub raft_address: SocketAddr,

    /// API address (IP:port for Guardian API)
    pub api_address: SocketAddr,

    /// Measurement hash (SHA256 of RTMRs) for quick validation
    pub measurement_hash: String,

    /// Unix timestamp of advertisement creation
    pub timestamp: u64,

    /// Signature over message (node_id || raft_address || api_address || measurement_hash || timestamp)
    /// Signed with node's private key (ECDSA secp256k1)
    pub signature: Vec<u8>,

    /// Public key for signature verification (33 bytes compressed secp256k1)
    pub public_key: Vec<u8>,
}

impl PeerAdvertisement {
    /// Create and sign a peer advertisement
    pub fn create(
        node_id: NodeId,
        raft_address: SocketAddr,
        api_address: SocketAddr,
        measurement_hash: String,
        private_key: &secp256k1::SecretKey,
    ) -> Result<Self, secp256k1::Error> {
        let timestamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs();

        let secp = secp256k1::Secp256k1::new();
        let public_key = secp256k1::PublicKey::from_secret_key(&secp, private_key);

        // Create message to sign
        let mut message_bytes = Vec::new();
        message_bytes.extend_from_slice(&node_id.to_le_bytes());
        message_bytes.extend_from_slice(raft_address.to_string().as_bytes());
        message_bytes.extend_from_slice(api_address.to_string().as_bytes());
        message_bytes.extend_from_slice(measurement_hash.as_bytes());
        message_bytes.extend_from_slice(&timestamp.to_le_bytes());

        // Hash and sign
        use sha2::{Digest, Sha256};
        let message_hash = Sha256::digest(&message_bytes);
        let message = secp256k1::Message::from_digest_slice(&message_hash)?;

        let signature = secp.sign_ecdsa(&message, private_key);

        Ok(Self {
            node_id,
            raft_address,
            api_address,
            measurement_hash,
            timestamp,
            signature: signature.serialize_compact().to_vec(),
            public_key: public_key.serialize().to_vec(),
        })
    }

    /// Verify advertisement signature
    pub fn verify_signature(&self) -> Result<bool, secp256k1::Error> {
        let secp = secp256k1::Secp256k1::new();

        // Reconstruct message
        let mut message_bytes = Vec::new();
        message_bytes.extend_from_slice(&self.node_id.to_le_bytes());
        message_bytes.extend_from_slice(self.raft_address.to_string().as_bytes());
        message_bytes.extend_from_slice(self.api_address.to_string().as_bytes());
        message_bytes.extend_from_slice(self.measurement_hash.as_bytes());
        message_bytes.extend_from_slice(&self.timestamp.to_le_bytes());

        // Hash
        use sha2::{Digest, Sha256};
        let message_hash = Sha256::digest(&message_bytes);
        let message = secp256k1::Message::from_digest_slice(&message_hash)?;

        // Verify
        let signature = secp256k1::ecdsa::Signature::from_compact(&self.signature)?;
        let public_key = secp256k1::PublicKey::from_slice(&self.public_key)?;

        Ok(secp.verify_ecdsa(&message, &signature, &public_key).is_ok())
    }
}

/// Response to peer list request
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PeerListResponse {
    pub peers: Vec<PeerAdvertisement>,
}

/// Response to advertisement submission
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AdvertiseResponse {
    pub accepted: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
}

// ============================================================================
// Gossiped Peer Cache
// ============================================================================

/// Cache for peer advertisements received via gossip
///
/// Maintains a map of node_id -> (advertisement, received_at) for all peers
/// discovered through gossip. This is merged with registry peers during
/// attestation discovery.
#[derive(Clone)]
pub struct GossipedPeerCache {
    /// Cached peer advertisements (node_id -> (advertisement, received_at))
    peers: Arc<RwLock<HashMap<NodeId, (PeerAdvertisement, Instant)>>>,
}

impl GossipedPeerCache {
    /// Create new empty cache
    pub fn new() -> Self {
        Self {
            peers: Arc::new(RwLock::new(HashMap::new())),
        }
    }

    /// Add or update peer advertisement
    ///
    /// Only updates if the new advertisement is newer than existing one.
    pub async fn add(&self, ad: PeerAdvertisement) {
        let node_id = ad.node_id; // Capture before move
        let mut peers = self.peers.write().await;

        // Check if this is newer than existing advertisement
        if let Some((existing, _)) = peers.get(&node_id) {
            if existing.timestamp >= ad.timestamp {
                // Existing is newer or same, ignore
                debug!(
                    node_id = node_id,
                    "Ignoring older/duplicate advertisement"
                );
                return;
            }
        }

        peers.insert(node_id, (ad, Instant::now()));
        debug!(node_id = node_id, "Added peer to gossip cache");

        // Update metrics
        crate::metrics::GOSSIP_PEERS_CACHED.set(peers.len() as i64);
    }

    /// Get all cached peers as BootstrapNode format (for PeerAttestationManager)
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
                        warn!(
                            node_id = ad.node_id,
                            "Skipping non-IPv4 peer in gossip cache"
                        );
                        None
                    }
                }
            })
            .collect()
    }

    /// Get specific peer advertisement
    pub async fn get(&self, node_id: NodeId) -> Option<PeerAdvertisement> {
        let peers = self.peers.read().await;
        peers.get(&node_id).map(|(ad, _)| ad.clone())
    }

    /// Get all advertisements (for API endpoint)
    pub async fn get_all_advertisements(&self) -> Vec<PeerAdvertisement> {
        let peers = self.peers.read().await;
        peers.values().map(|(ad, _)| ad.clone()).collect()
    }

    /// Remove peer from cache
    pub async fn remove(&self, node_id: NodeId) {
        let mut peers = self.peers.write().await;
        peers.remove(&node_id);

        // Update metrics
        crate::metrics::GOSSIP_PEERS_CACHED.set(peers.len() as i64);
    }

    /// Count of cached peers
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

/// Configuration for gossip protocol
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

/// Peer Gossip Manager
///
/// Implements hybrid push-pull gossip:
/// - Pull: Periodically request peer lists from random trusted peers
/// - Push: Broadcast self-advertisement when cluster membership changes
pub struct PeerGossipManager {
    node_id: NodeId,
    raft_address: SocketAddr,
    api_address: SocketAddr,
    private_key_bytes: [u8; 32], // Store as bytes, reconstruct SecretKey as needed
    measurement_hash: String,

    trusted_peers: Arc<TrustedPeerRegistry>,
    gossip_cache: Arc<GossipedPeerCache>,

    config: GossipConfig,
}

impl PeerGossipManager {
    /// Create new gossip manager
    pub fn new(
        node_id: NodeId,
        raft_address: SocketAddr,
        api_address: SocketAddr,
        private_key: &secp256k1::SecretKey,
        measurement_hash: String,
        trusted_peers: Arc<TrustedPeerRegistry>,
        gossip_cache: Arc<GossipedPeerCache>,
        config: GossipConfig,
    ) -> Self {
        let private_key_bytes: [u8; 32] = private_key.secret_bytes();
        Self {
            node_id,
            raft_address,
            api_address,
            private_key_bytes,
            measurement_hash,
            trusted_peers,
            gossip_cache,
            config,
        }
    }

    /// Run gossip manager forever (pull loop)
    pub async fn run(self) -> ! {
        info!(
            "Peer gossip manager started (pull every {}s)",
            self.config.pull_interval_secs
        );

        loop {
            // Pull peer list from random trusted peer
            self.pull_peer_list().await;

            tokio::time::sleep(Duration::from_secs(self.config.pull_interval_secs)).await;
        }
    }

    /// Pull peer list from a random trusted peer
    async fn pull_peer_list(&self) {
        let trusted_nodes = self.trusted_peers.get_trusted_nodes().await;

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
        }; // rng dropped here

        // Skip self
        if random_peer == self.node_id {
            return;
        }

        debug!(peer = random_peer, "Pulling peer list from trusted peer");

        // Convert node_id to IP address
        let peer_ip = self.node_id_to_ip(random_peer);

        // Request peer list via API (port 8444 - RAFT API)
        let url = format!("http://{}:8444/raft/peers", peer_ip);

        let client = reqwest::Client::new();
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
                                    warn!("Invalid advertisement: {}", e);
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

    /// Validate advertisement and add to cache
    async fn validate_and_add_advertisement(&self, ad: PeerAdvertisement) -> Result<(), String> {
        crate::metrics::GOSSIP_ADVERTISEMENTS_RECEIVED.inc();

        // 1. Verify signature
        match ad.verify_signature() {
            Ok(true) => {} // Valid
            Ok(false) => {
                crate::metrics::GOSSIP_ADVERTISEMENTS_REJECTED
                    .with_label_values(&["invalid_signature"])
                    .inc();
                return Err("Invalid signature".to_string());
            }
            Err(e) => {
                crate::metrics::GOSSIP_ADVERTISEMENTS_REJECTED
                    .with_label_values(&["signature_error"])
                    .inc();
                return Err(format!("Signature error: {}", e));
            }
        }

        // 2. Check timestamp not too old
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs();
        let age_hours = (now.saturating_sub(ad.timestamp)) / 3600;

        if age_hours > self.config.max_advertisement_age_hours {
            crate::metrics::GOSSIP_ADVERTISEMENTS_REJECTED
                .with_label_values(&["too_old"])
                .inc();
            return Err(format!("Advertisement too old: {} hours", age_hours));
        }

        // 3. Skip self
        if ad.node_id == self.node_id {
            return Ok(()); // Not an error, just skip
        }

        // 4. Add to cache (PeerAttestationManager will verify attestation later)
        self.gossip_cache.add(ad).await;

        Ok(())
    }

    /// Push advertisement to all trusted peers (called on cluster changes)
    pub async fn push_advertisement(&self) {
        let trusted_nodes = self.trusted_peers.get_trusted_nodes().await;

        if trusted_nodes.is_empty() {
            return;
        }

        // Reconstruct private key from bytes
        let private_key = match secp256k1::SecretKey::from_slice(&self.private_key_bytes) {
            Ok(key) => key,
            Err(e) => {
                error!("Failed to reconstruct private key: {}", e);
                return;
            }
        };

        // Create self-advertisement
        let ad = match PeerAdvertisement::create(
            self.node_id,
            self.raft_address,
            self.api_address,
            self.measurement_hash.clone(),
            &private_key,
        ) {
            Ok(ad) => ad,
            Err(e) => {
                error!("Failed to create advertisement: {}", e);
                return;
            }
        };

        info!(
            peer_count = trusted_nodes.len(),
            "Broadcasting advertisement to trusted peers"
        );

        // Broadcast to all trusted peers
        for peer_id in trusted_nodes {
            if peer_id == self.node_id {
                continue; // Skip self
            }

            self.send_advertisement_to_peer(peer_id, ad.clone()).await;
        }
    }

    /// Send advertisement to specific peer
    async fn send_advertisement_to_peer(&self, peer_id: NodeId, ad: PeerAdvertisement) {
        let peer_ip = self.node_id_to_ip(peer_id);
        let url = format!("http://{}:8444/raft/advertise", peer_ip);

        let client = reqwest::Client::new();
        match client.post(&url).json(&ad).send().await {
            Ok(response) => {
                if response.status().is_success() {
                    crate::metrics::GOSSIP_ADVERTISEMENTS_SENT.inc();
                } else {
                    debug!(peer = peer_id, "Peer rejected advertisement");
                }
            }
            Err(e) => debug!(peer = peer_id, "Failed to send advertisement: {}", e),
        }
    }

    /// Convert node_id back to IP address
    fn node_id_to_ip(&self, node_id: NodeId) -> std::net::Ipv4Addr {
        let ip_bytes = [
            ((node_id >> 24) & 0xFF) as u8,
            ((node_id >> 16) & 0xFF) as u8,
            ((node_id >> 8) & 0xFF) as u8,
            (node_id & 0xFF) as u8,
        ];
        std::net::Ipv4Addr::from(ip_bytes)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::Ipv4Addr;

    #[test]
    fn test_peer_advertisement_create_and_verify() {
        let secp = secp256k1::Secp256k1::new();
        let (private_key, _) = secp.generate_keypair(&mut rand::thread_rng());

        let ad = PeerAdvertisement::create(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "abc123".to_string(),
            &private_key,
        )
        .unwrap();

        assert!(ad.verify_signature().unwrap());
    }

    #[test]
    fn test_peer_advertisement_wrong_key() {
        let secp = secp256k1::Secp256k1::new();
        let (private_key1, _) = secp.generate_keypair(&mut rand::thread_rng());
        let (private_key2, _) = secp.generate_keypair(&mut rand::thread_rng());

        let mut ad = PeerAdvertisement::create(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "abc123".to_string(),
            &private_key1,
        )
        .unwrap();

        // Replace public key with different one
        let public_key2 = secp256k1::PublicKey::from_secret_key(&secp, &private_key2);
        ad.public_key = public_key2.serialize().to_vec();

        // Should fail verification
        assert!(!ad.verify_signature().unwrap());
    }

    #[tokio::test]
    async fn test_gossip_cache_add_and_get() {
        let cache = GossipedPeerCache::new();
        let secp = secp256k1::Secp256k1::new();
        let (private_key, _) = secp.generate_keypair(&mut rand::thread_rng());

        let ad = PeerAdvertisement::create(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "abc123".to_string(),
            &private_key,
        )
        .unwrap();

        cache.add(ad.clone()).await;

        let result = cache.get(123456).await;
        assert!(result.is_some());
        assert_eq!(result.unwrap().node_id, 123456);
    }

    #[tokio::test]
    async fn test_gossip_cache_newer_replaces_older() {
        let cache = GossipedPeerCache::new();
        let secp = secp256k1::Secp256k1::new();
        let (private_key, _) = secp.generate_keypair(&mut rand::thread_rng());

        // Create older advertisement
        let mut ad_old = PeerAdvertisement::create(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "old".to_string(),
            &private_key,
        )
        .unwrap();
        ad_old.timestamp = 1000;

        // Add older
        cache.add(ad_old).await;

        // Create newer advertisement
        let mut ad_new = PeerAdvertisement::create(
            123456,
            "192.168.1.21:8444".parse().unwrap(),
            "192.168.1.21:8443".parse().unwrap(),
            "new".to_string(),
            &private_key,
        )
        .unwrap();
        ad_new.timestamp = 2000;

        // Add newer
        cache.add(ad_new).await;

        // Should have new one
        let result = cache.get(123456).await.unwrap();
        assert_eq!(result.measurement_hash, "new");
        assert_eq!(result.timestamp, 2000);
    }

    #[tokio::test]
    async fn test_gossip_cache_older_ignored() {
        let cache = GossipedPeerCache::new();
        let secp = secp256k1::Secp256k1::new();
        let (private_key, _) = secp.generate_keypair(&mut rand::thread_rng());

        // Create newer advertisement
        let mut ad_new = PeerAdvertisement::create(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "new".to_string(),
            &private_key,
        )
        .unwrap();
        ad_new.timestamp = 2000;

        // Add newer first
        cache.add(ad_new).await;

        // Create older advertisement
        let mut ad_old = PeerAdvertisement::create(
            123456,
            "192.168.1.21:8444".parse().unwrap(),
            "192.168.1.21:8443".parse().unwrap(),
            "old".to_string(),
            &private_key,
        )
        .unwrap();
        ad_old.timestamp = 1000;

        // Try to add older
        cache.add(ad_old).await;

        // Should still have new one
        let result = cache.get(123456).await.unwrap();
        assert_eq!(result.measurement_hash, "new");
        assert_eq!(result.timestamp, 2000);
    }

    #[tokio::test]
    async fn test_gossip_cache_get_all() {
        let cache = GossipedPeerCache::new();
        let secp = secp256k1::Secp256k1::new();
        let (private_key, _) = secp.generate_keypair(&mut rand::thread_rng());

        // Add multiple peers
        for i in 0..5 {
            let ip = Ipv4Addr::new(192, 168, 1, 20 + i);
            let node_id = u32::from(ip) as u64;

            let ad = PeerAdvertisement::create(
                node_id,
                SocketAddr::new(std::net::IpAddr::V4(ip), 8444),
                SocketAddr::new(std::net::IpAddr::V4(ip), 8443),
                format!("hash{}", i),
                &private_key,
            )
            .unwrap();

            cache.add(ad).await;
        }

        let all = cache.get_all().await;
        assert_eq!(all.len(), 5);
    }
}
