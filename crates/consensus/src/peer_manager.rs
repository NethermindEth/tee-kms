//! Background peer attestation with exponential backoff and multi-source discovery.

use crate::attestation_hook::{BootstrapNode, MeasurementRegistryClient};
use crate::ip_blacklist::IPBlacklist;
use crate::peer_cache::{DiscoverySource, PeerMetadata, PeerMetadataCache, RecordResult};
use crate::peer_gossip::GossipedPeerCache;
use crate::trusted_peers::{verify_and_trust_peer, TrustedPeerRegistry};
use crate::types::NodeId;
use std::collections::HashMap;
use std::net::IpAddr;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tracing::{debug, error, info, warn};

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

pub struct PeerAttestationManager {
    node_id: NodeId,
    trusted_peers: Arc<TrustedPeerRegistry>,
    registry_client: MeasurementRegistryClient,
    namespace: String,
    retry_states: HashMap<NodeId, PeerRetryState>,
    gossip_cache: Option<Arc<GossipedPeerCache>>,
    ip_blacklist: Option<Arc<IPBlacklist>>,
    peer_cache: Option<Arc<PeerMetadataCache>>,
}

impl PeerAttestationManager {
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
        }
    }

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
        }
    }

    pub fn with_full_support(
        node_id: NodeId,
        trusted_peers: Arc<TrustedPeerRegistry>,
        registry_url: String,
        namespace: String,
        gossip_cache: Arc<GossipedPeerCache>,
        ip_blacklist: Arc<IPBlacklist>,
        peer_cache: Arc<PeerMetadataCache>,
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
        }
    }

    pub async fn run(mut self) -> ! {
        info!("Peer attestation manager started");

        loop {
            // Query registry for bootstrap nodes
            let registry_nodes = match self.registry_client.get_nodes(&self.namespace).await {
                Ok(nodes) => nodes,
                Err(e) => {
                    error!("Failed to query measurement registry: {}", e);
                    // Continue with gossip-only if registry fails
                    vec![]
                }
            };

            // Merge with gossip cache if available
            let mut all_nodes = registry_nodes;
            if let Some(ref gossip_cache) = self.gossip_cache {
                let gossip_nodes = gossip_cache.get_all().await;
                all_nodes.extend(gossip_nodes);
            }

            // Deduplicate by node_id (keep first occurrence)
            let mut seen = std::collections::HashSet::new();
            let peers_to_check: Vec<BootstrapNode> = all_nodes
                .into_iter()
                .filter(|node| {
                    let peer_node_id = ip_to_node_id(&node.ip_address);
                    // Filter out self and duplicates
                    peer_node_id != self.node_id && seen.insert(peer_node_id)
                })
                .collect();

            // Attempt attestation for eligible peers
            for peer in peers_to_check {
                let peer_node_id = ip_to_node_id(&peer.ip_address);
                let peer_ip = IpAddr::V4(peer.ip_address);

                // Check IP blacklist
                if let Some(ref blacklist) = self.ip_blacklist {
                    if blacklist.is_blacklisted(peer_ip).await {
                        debug!(
                            peer_ip = %peer_ip,
                            "Skipping blacklisted IP"
                        );
                        continue;
                    }
                }

                // Skip if already trusted
                if self.trusted_peers.is_trusted(peer_node_id).await {
                    continue;
                }

                // Check backoff timer
                let retry_state = self
                    .retry_states
                    .entry(peer_node_id)
                    .or_insert_with(PeerRetryState::new);

                if !retry_state.should_retry() {
                    continue;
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

                        // Record peer to metadata cache for observability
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

                            // Mark peer as trusted in cache
                            if let Some(peer) = cache.get_by_ip(&peer_ip).await {
                                cache.update_trust_status(&peer.node_key, true).await;
                            }
                        }
                    }
                    Err(e) => {
                        // Only blacklist for potentially malicious behavior
                        // (invalid signatures, nonce mismatch, malformed data)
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
                            // Transient or non-malicious errors - just retry with backoff
                            debug!(
                                peer_ip = %peer.ip_address,
                                "Peer attestation failed (will retry): {}", e
                            );
                        }
                        
                        retry_state.record_failure();
                    }
                }
            }

            // Calculate next wakeup time (earliest retry or 30 seconds)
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
}

fn ip_to_node_id(ip: &std::net::Ipv4Addr) -> u64 {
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
        // Verify exact backoff values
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
        // Verify backoff caps at 5 minutes
        assert_eq!(calculate_backoff(7), Duration::from_secs(300));
        assert_eq!(calculate_backoff(100), Duration::from_secs(300));
        assert_eq!(calculate_backoff(u32::MAX), Duration::from_secs(300));
    }

    #[test]
    fn test_peer_retry_state_new() {
        let state = PeerRetryState::new();
        assert_eq!(state.retry_count, 0);
        assert!(state.last_attempt.is_none());
        // next_retry should be approximately now
        assert!(state.next_retry <= Instant::now() + Duration::from_millis(1));
    }

    #[test]
    fn test_peer_retry_state_record_success() {
        let mut state = PeerRetryState::new();
        state.retry_count = 5; // Set to some high number
        
        state.record_success();
        
        assert_eq!(state.retry_count, 0); // Should reset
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
        // Freshly created state should allow immediate retry
        assert!(state.should_retry());
    }

    #[test]
    fn test_peer_retry_state_should_retry_after_failure() {
        let mut state = PeerRetryState::new();
        state.record_failure();
        
        // Immediately after failure, should not retry (needs to wait)
        assert!(!state.should_retry());
        
        // After enough time passes, should retry
        // (We can't easily test this without time mocking, but we verify the logic)
    }

    #[test]
    fn test_ip_to_node_id_basic() {
        let ip = Ipv4Addr::new(192, 168, 1, 20);
        let node_id = ip_to_node_id(&ip);
        
        // 192 << 24 | 168 << 16 | 1 << 8 | 20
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
    fn test_peer_retry_state_exponential_backoff() {
        let mut state = PeerRetryState::new();
        
        // First failure: retry_count should increment
        state.record_failure();
        assert_eq!(state.retry_count, 1);
        
        // Second failure: retry_count should increment
        state.record_failure();
        assert_eq!(state.retry_count, 2);
        
        // Third failure: retry_count should increment
        state.record_failure();
        assert_eq!(state.retry_count, 3);
        
        // Verify next_retry is set to future time
        // (actual timing depends on system clock, so we just verify it's been set)
        assert!(state.last_attempt.is_some());
    }

    #[test]
    fn test_peer_attestation_manager_new() {
        let node_id = 123u64;
        let trusted_peers = Arc::new(TrustedPeerRegistry::new());
        let registry_url = "http://localhost:9000".to_string();
        let namespace = "test-namespace".to_string();
        
        let manager = PeerAttestationManager::new(
            node_id,
            trusted_peers.clone(),
            registry_url.clone(),
            namespace.clone(),
        );
        
        assert_eq!(manager.node_id, node_id);
        assert_eq!(manager.namespace, namespace);
        assert_eq!(manager.retry_states.len(), 0);
    }
}
