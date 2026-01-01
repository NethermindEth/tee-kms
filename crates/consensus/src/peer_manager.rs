//! Background peer attestation with RAFT membership integration.
//!
//! # Overview
//!
//! The `PeerAttestationManager` is the bridge between peer discovery/attestation
//! and RAFT cluster membership. It:
//!
//! 1. Discovers peers via measurement registry and gossip
//! 2. Performs TDX attestation verification
//! 3. Updates `TrustedPeerRegistry` on success
//! 4. Notifies `RaftNode` to add newly-attested peers to the cluster
//!
//! # Security Model
//!
//! ```text
//! ┌─────────────────────────────────────────────────────────────────┐
//! │                    PeerAttestationManager                        │
//! │                                                                  │
//! │  1. Discovery: Query registry + gossip cache                    │
//! │  2. Attestation: verify_and_trust_peer()                        │
//! │  3. Trust: TrustedPeerRegistry.mark_trusted()                   │
//! │  4. Membership: RaftNode.add_peer() (if leader)                 │
//! │                                                                  │
//! └─────────────────────────────────────────────────────────────────┘
//!                               │
//!                               ▼
//! ┌─────────────────────────────────────────────────────────────────┐
//! │                    TrustedPeerRegistry                           │
//! │  - Router checks this before each RPC                           │
//! │  - Untrusted peers appear as "unreachable" to OpenRaft          │
//! └─────────────────────────────────────────────────────────────────┘
//! ```
//!
//! # Why Not Direct RAFT Join?
//!
//! The old model had nodes send `JoinRequest` with attestation to the leader.
//! This coupled attestation verification into the RAFT layer.
//!
//! The new model keeps RAFT simple:
//! - RAFT doesn't know about attestation
//! - `PeerAttestationManager` handles all attestation
//! - Once trusted, `PeerAttestationManager` tells RAFT to add the peer
//! - Even if `add_peer()` fails (we're not leader), the Router still allows RPC
//!   because the peer is in `TrustedPeerRegistry`

use crate::attestation_hook::{BootstrapNode, MeasurementRegistryClient};
use crate::ip_blacklist::IPBlacklist;
use crate::peer_cache::{DiscoverySource, PeerMetadata, PeerMetadataCache, RecordResult};
use crate::peer_gossip::GossipedPeerCache;
use crate::trusted_peers::{verify_and_trust_peer, TrustedPeerRegistry};
use crate::types::NodeId;
use crate::RaftNode;
use std::collections::HashMap;
use std::net::{IpAddr, SocketAddr};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::RwLock;
use tracing::{debug, error, info, warn};

/// Retry state for peer attestation attempts
struct PeerRetryState {
    last_attempt: Option<Instant>,
    retry_count: u32,
    next_retry: Instant,
}

impl PeerRetryState {
    fn new() -> Self {
        Self {
            last_attempt: None,
            retry_count: 0,
            next_retry: Instant::now(),
        }
    }

    fn record_success(&mut self) {
        self.last_attempt = Some(Instant::now());
        self.retry_count = 0;
    }

    fn record_failure(&mut self) {
        self.last_attempt = Some(Instant::now());
        self.retry_count += 1;
        self.next_retry = Instant::now() + calculate_backoff(self.retry_count);
    }

    fn should_retry(&self) -> bool {
        Instant::now() >= self.next_retry
    }
}

fn calculate_backoff(retry_count: u32) -> Duration {
    match retry_count {
        0 => Duration::from_secs(1),
        1 => Duration::from_secs(2),
        2 => Duration::from_secs(5),
        3 => Duration::from_secs(10),
        4 => Duration::from_secs(15),
        5 => Duration::from_secs(30),
        6 => Duration::from_secs(60),
        _ => Duration::from_secs(300), // Cap at 5 minutes
    }
}

/// Background peer attestation manager with RAFT membership integration.
///
/// Runs as a background task, continuously:
/// 1. Discovering peers from registry and gossip
/// 2. Attempting attestation with exponential backoff
/// 3. Updating trusted peer registry
/// 4. Notifying RAFT to add newly-trusted peers
pub struct PeerAttestationManager {
    node_id: NodeId,
    trusted_peers: Arc<TrustedPeerRegistry>,
    registry_client: MeasurementRegistryClient,
    namespace: String,
    retry_states: HashMap<NodeId, PeerRetryState>,
    gossip_cache: Option<Arc<GossipedPeerCache>>,
    ip_blacklist: Option<Arc<IPBlacklist>>,
    peer_cache: Option<Arc<PeerMetadataCache>>,
    /// Optional RaftNode reference for triggering membership changes
    raft_node: Option<Arc<RwLock<Option<Arc<RaftNode>>>>>,
}

impl PeerAttestationManager {
    /// Create a basic manager without gossip or RAFT integration
    pub fn new(
        node_id: NodeId,
        trusted_peers: Arc<TrustedPeerRegistry>,
        registry_url: String,
        namespace: String,
    ) -> Self {
        Self {
            node_id,
            trusted_peers,
            registry_client: MeasurementRegistryClient::new(registry_url),
            namespace,
            retry_states: HashMap::new(),
            gossip_cache: None,
            ip_blacklist: None,
            peer_cache: None,
            raft_node: None,
        }
    }

    /// Create manager with gossip support
    pub fn with_gossip(
        node_id: NodeId,
        trusted_peers: Arc<TrustedPeerRegistry>,
        registry_url: String,
        namespace: String,
        gossip_cache: Arc<GossipedPeerCache>,
        ip_blacklist: Arc<IPBlacklist>,
    ) -> Self {
        Self {
            node_id,
            trusted_peers,
            registry_client: MeasurementRegistryClient::new(registry_url),
            namespace,
            retry_states: HashMap::new(),
            gossip_cache: Some(gossip_cache),
            ip_blacklist: Some(ip_blacklist),
            peer_cache: None,
            raft_node: None,
        }
    }

    /// Create manager with full support including RAFT membership integration
    pub fn with_full_support(
        node_id: NodeId,
        trusted_peers: Arc<TrustedPeerRegistry>,
        registry_url: String,
        namespace: String,
        gossip_cache: Arc<GossipedPeerCache>,
        ip_blacklist: Arc<IPBlacklist>,
        peer_cache: Arc<PeerMetadataCache>,
        raft_node: Arc<RwLock<Option<Arc<RaftNode>>>>,
    ) -> Self {
        Self {
            node_id,
            trusted_peers,
            registry_client: MeasurementRegistryClient::new(registry_url),
            namespace,
            retry_states: HashMap::new(),
            gossip_cache: Some(gossip_cache),
            ip_blacklist: Some(ip_blacklist),
            peer_cache: Some(peer_cache),
            raft_node: Some(raft_node),
        }
    }

    /// Run the attestation manager forever
    pub async fn run(mut self) -> ! {
        info!("Peer attestation manager started");

        loop {
            self.attestation_cycle().await;

            // Calculate next wakeup time
            let next_wakeup = self
                .retry_states
                .values()
                .map(|s| s.next_retry)
                .min()
                .unwrap_or_else(|| Instant::now() + Duration::from_secs(30));

            let sleep_duration = next_wakeup.saturating_duration_since(Instant::now());
            tokio::time::sleep(sleep_duration.max(Duration::from_secs(1))).await;
        }
    }

    /// Single attestation cycle - discover and attest peers
    async fn attestation_cycle(&mut self) {
        // Query registry for bootstrap nodes
        let registry_nodes = match self.registry_client.get_nodes(&self.namespace).await {
            Ok(nodes) => nodes,
            Err(e) => {
                error!("Failed to query measurement registry: {}", e);
                vec![]
            }
        };

        // Merge with gossip cache if available
        let mut all_nodes = registry_nodes;
        if let Some(ref gossip_cache) = self.gossip_cache {
            let gossip_nodes = gossip_cache.get_all().await;
            all_nodes.extend(gossip_nodes);
        }

        // Deduplicate by node_id
        let mut seen = std::collections::HashSet::new();
        let peers_to_check: Vec<BootstrapNode> = all_nodes
            .into_iter()
            .filter(|node| {
                let peer_node_id = ip_to_node_id(&node.ip_address);
                peer_node_id != self.node_id && seen.insert(peer_node_id)
            })
            .collect();

        // Attempt attestation for each peer
        for peer in peers_to_check {
            self.try_attest_peer(&peer).await;
        }
    }

    /// Attempt to attest a single peer
    async fn try_attest_peer(&mut self, peer: &BootstrapNode) {
        let peer_node_id = ip_to_node_id(&peer.ip_address);
        let peer_ip = IpAddr::V4(peer.ip_address);

        // Check IP blacklist
        if let Some(ref blacklist) = self.ip_blacklist {
            if blacklist.is_blacklisted(peer_ip).await {
                debug!(peer_ip = %peer_ip, "Skipping blacklisted IP");
                return;
            }
        }

        // Skip if already trusted
        if self.trusted_peers.is_trusted(peer_node_id).await {
            return;
        }

        // Check backoff timer
        let retry_state = self
            .retry_states
            .entry(peer_node_id)
            .or_insert_with(PeerRetryState::new);

        if !retry_state.should_retry() {
            return;
        }

        debug!(
            peer_node_id = peer_node_id,
            retry_count = retry_state.retry_count,
            "Attempting peer attestation"
        );

        // Attempt attestation
        match verify_and_trust_peer(
            &self.trusted_peers,
            &self.registry_client,
            &self.namespace,
            peer_node_id,
            &peer.ip_address,
            peer.api_port,
        )
        .await
        {
            Ok(attestation_result) => {
                retry_state.record_success();

                info!(
                    peer_ip = %peer.ip_address,
                    peer_node_id = peer_node_id,
                    "Peer attestation successful"
                );

                // Record in metadata cache for observability
                if let Some(ref cache) = self.peer_cache {
                    let metadata = PeerMetadata::from_attestation(
                        peer_ip,
                        peer.raft_port,
                        peer.api_port,
                        attestation_result.tdx_info,
                        DiscoverySource::DirectConnection,
                    );

                    match cache.record_peer(metadata).await {
                        RecordResult::Added => {
                            debug!(peer_ip = %peer_ip, "Recorded new peer in metadata cache");
                        }
                        RecordResult::Updated => {
                            debug!(peer_ip = %peer_ip, "Updated peer in metadata cache");
                        }
                    }

                    if let Some(peer_meta) = cache.get_by_ip(&peer_ip).await {
                        cache.update_trust_status(&peer_meta.node_key, true).await;
                    }
                }

                // Try to add to RAFT cluster (if we're the leader)
                self.try_add_to_cluster(peer_node_id, peer.ip_address, peer.raft_port)
                    .await;
            }
            Err(e) => {
                if e.should_blacklist() {
                    warn!(
                        peer_ip = %peer.ip_address,
                        "Peer attestation failed (blacklisting): {}", e
                    );
                    if let Some(ref blacklist) = self.ip_blacklist {
                        blacklist
                            .blacklist(peer_ip, format!("Attestation failed: {}", e))
                            .await;
                    }
                } else {
                    debug!(
                        peer_ip = %peer.ip_address,
                        "Peer attestation failed (will retry): {}", e
                    );
                }

                retry_state.record_failure();
            }
        }
    }

    /// Try to add a newly-attested peer to the RAFT cluster.
    ///
    /// This is a best-effort operation:
    /// - If we're not the leader, this will fail (which is fine)
    /// - If RAFT is not initialized yet, this will be skipped
    /// - The peer is already trusted, so RPC will work regardless
    async fn try_add_to_cluster(
        &self,
        peer_node_id: NodeId,
        peer_ip: std::net::Ipv4Addr,
        raft_port: u16,
    ) {
        let raft_node = match &self.raft_node {
            Some(rn) => rn,
            None => {
                debug!("No RaftNode configured, skipping membership update");
                return;
            }
        };

        let raft_node_guard = raft_node.read().await;
        let raft_node = match &*raft_node_guard {
            Some(rn) => rn,
            None => {
                debug!("RaftNode not yet initialized, skipping membership update");
                return;
            }
        };

        // Only the leader can add peers
        if !raft_node.is_leader().await {
            debug!(
                peer_node_id = peer_node_id,
                "Not leader, cannot add peer to cluster"
            );
            return;
        }

        let peer_addr: SocketAddr = format!("{}:{}", peer_ip, raft_port)
            .parse()
            .expect("Valid socket address");

        match raft_node.add_peer(peer_node_id, peer_addr).await {
            Ok(()) => {
                info!(
                    peer_node_id = peer_node_id,
                    peer_addr = %peer_addr,
                    "Added newly-attested peer to RAFT cluster"
                );
            }
            Err(e) => {
                // This is not fatal - the peer is still trusted and can communicate
                // A subsequent leader might add them, or they might already be a member
                warn!(
                    peer_node_id = peer_node_id,
                    "Failed to add peer to RAFT cluster: {}", e
                );
            }
        }
    }
}

/// Convert IPv4 address to node ID
pub fn ip_to_node_id(ip: &std::net::Ipv4Addr) -> u64 {
    ip.octets()
        .into_iter()
        .fold(0, |acc, octet| acc << 8 | octet as u64)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::Ipv4Addr;

    #[test]
    fn test_calculate_backoff_sequence() {
        assert_eq!(calculate_backoff(0), Duration::from_secs(1));
        assert_eq!(calculate_backoff(1), Duration::from_secs(2));
        assert_eq!(calculate_backoff(2), Duration::from_secs(5));
        assert_eq!(calculate_backoff(3), Duration::from_secs(10));
        assert_eq!(calculate_backoff(4), Duration::from_secs(15));
        assert_eq!(calculate_backoff(5), Duration::from_secs(30));
        assert_eq!(calculate_backoff(6), Duration::from_secs(60));
    }

    #[test]
    fn test_calculate_backoff_cap() {
        assert_eq!(calculate_backoff(7), Duration::from_secs(300));
        assert_eq!(calculate_backoff(100), Duration::from_secs(300));
        assert_eq!(calculate_backoff(u32::MAX), Duration::from_secs(300));
    }

    #[test]
    fn test_peer_retry_state_new() {
        let state = PeerRetryState::new();
        assert_eq!(state.retry_count, 0);
        assert!(state.last_attempt.is_none());
        assert!(state.next_retry <= Instant::now() + Duration::from_millis(1));
    }

    #[test]
    fn test_peer_retry_state_record_success() {
        let mut state = PeerRetryState::new();
        state.retry_count = 5;

        state.record_success();

        assert_eq!(state.retry_count, 0);
        assert!(state.last_attempt.is_some());
    }

    #[test]
    fn test_peer_retry_state_record_failure() {
        let mut state = PeerRetryState::new();

        state.record_failure();
        assert_eq!(state.retry_count, 1);

        state.record_failure();
        assert_eq!(state.retry_count, 2);

        state.record_failure();
        assert_eq!(state.retry_count, 3);
    }

    #[test]
    fn test_peer_retry_state_should_retry_immediate() {
        let state = PeerRetryState::new();
        assert!(state.should_retry());
    }

    #[test]
    fn test_peer_retry_state_should_retry_after_failure() {
        let mut state = PeerRetryState::new();
        state.record_failure();

        // Immediately after failure, should not retry
        assert!(!state.should_retry());
    }

    #[test]
    fn test_ip_to_node_id_basic() {
        let ip = Ipv4Addr::new(192, 168, 1, 20);
        let node_id = ip_to_node_id(&ip);

        let expected: u64 = (192 << 24) | (168 << 16) | (1 << 8) | 20;
        assert_eq!(node_id, expected);
    }

    #[test]
    fn test_ip_to_node_id_zeros() {
        let ip = Ipv4Addr::new(0, 0, 0, 0);
        let node_id = ip_to_node_id(&ip);
        assert_eq!(node_id, 0);
    }

    #[test]
    fn test_ip_to_node_id_max() {
        let ip = Ipv4Addr::new(255, 255, 255, 255);
        let node_id = ip_to_node_id(&ip);

        let expected: u64 = (255u64 << 24) | (255u64 << 16) | (255u64 << 8) | 255u64;
        assert_eq!(node_id, expected);
    }

    #[test]
    fn test_ip_to_node_id_different_ips() {
        let ip1 = Ipv4Addr::new(10, 0, 0, 1);
        let ip2 = Ipv4Addr::new(10, 0, 0, 2);

        let node_id1 = ip_to_node_id(&ip1);
        let node_id2 = ip_to_node_id(&ip2);

        assert_ne!(node_id1, node_id2);
    }

    #[test]
    fn test_peer_attestation_manager_new() {
        let node_id = 123u64;
        let trusted_peers = Arc::new(TrustedPeerRegistry::new());
        let registry_url = "http://localhost:9000".to_string();
        let namespace = "test-namespace".to_string();

        let manager = PeerAttestationManager::new(
            node_id,
            trusted_peers,
            registry_url,
            namespace.clone(),
        );

        assert_eq!(manager.node_id, node_id);
        assert_eq!(manager.namespace, namespace);
        assert_eq!(manager.retry_states.len(), 0);
        assert!(manager.raft_node.is_none());
    }
}
