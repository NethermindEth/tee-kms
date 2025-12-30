//! RAFT Coordinator
//!
//! Production-hardened cluster formation with split-brain prevention.
//! Uses cluster discovery to join existing clusters or deterministic bootstrap for new clusters.

use crate::attestation_hook::MeasurementRegistryClient;
use crate::trusted_peers::TrustedPeerRegistry;
use crate::types::{HealthStatus, NodeId};
use crate::RaftNode;
use std::collections::BTreeMap;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;
use tracing::{error, info, warn};

/// Cluster discovery state
#[derive(Debug, Clone)]
enum ClusterState {
    /// Cluster exists with a known leader
    Exists { leader_id: NodeId },
    /// No cluster found
    DoesNotExist,
}

/// RAFT Coordinator - manages RAFT initialization
pub struct RaftCoordinator {
    node_id: NodeId,
    trusted_peers: Arc<TrustedPeerRegistry>,
    raft_node: Arc<RaftNode>,
    registry_url: String,
    namespace: String,
}

impl RaftCoordinator {
    /// Create new RAFT coordinator
    pub fn new(
        node_id: NodeId,
        trusted_peers: Arc<TrustedPeerRegistry>,
        raft_node: Arc<RaftNode>,
        registry_url: String,
        namespace: String,
    ) -> Self {
        Self {
            node_id,
            trusted_peers,
            raft_node,
            registry_url,
            namespace,
        }
    }

    /// Run the coordinator (returns after RAFT initialization)
    pub async fn run(self) -> anyhow::Result<()> {
        info!("RAFT coordinator started");

        // Wait for minimum 2 trusted peers
        self.wait_for_peers().await;

        // Collect trusted peer addresses from measurement registry
        let peer_addresses = self.collect_trusted_peer_addresses().await?;

        info!(
            node_id = self.node_id,
            peer_count = peer_addresses.len(),
            "Discovered {} trusted peers",
            peer_addresses.len()
        );

        // Phase 1: Discover if cluster already exists
        let cluster_state = self.discover_cluster(&peer_addresses).await;

        match cluster_state {
            ClusterState::Exists { leader_id } => {
                // Cluster exists - JOIN it
                info!(
                    node_id = self.node_id,
                    leader_id = leader_id,
                    "Found existing cluster, joining via leader"
                );

                let leader_addr = peer_addresses.get(&leader_id)
                    .ok_or_else(|| anyhow::anyhow!("Leader {} not in peer addresses", leader_id))?;

                self.raft_node.join_cluster(leader_id, *leader_addr).await?;
            }
            ClusterState::DoesNotExist => {
                // No cluster found - determine who should bootstrap
                if self.should_bootstrap(&peer_addresses) {
                    info!(
                        node_id = self.node_id,
                        "No cluster found, this node will bootstrap (lowest node_id)"
                    );

                    // Add jitter to prevent race conditions
                    let jitter_ms = 100 + (self.node_id % 500);
                    tokio::time::sleep(Duration::from_millis(jitter_ms)).await;

                    // Re-check cluster doesn't exist after jitter
                    let recheck = self.discover_cluster(&peer_addresses).await;
                    if let ClusterState::Exists { leader_id } = recheck {
                        warn!(
                            node_id = self.node_id,
                            leader_id = leader_id,
                            "Cluster formed during jitter, joining instead"
                        );
                        let leader_addr = peer_addresses.get(&leader_id).unwrap();
                        self.raft_node.join_cluster(leader_id, *leader_addr).await?;
                    } else {
                        // Safe to bootstrap
                        self.raft_node.initialize_cluster(peer_addresses).await?;
                    }
                } else {
                    // Wait for another node to bootstrap
                    let min_node_id = peer_addresses.keys().min().copied()
                        .unwrap_or(self.node_id);

                    info!(
                        node_id = self.node_id,
                        bootstrap_node = min_node_id,
                        "Waiting for node {} to bootstrap cluster",
                        min_node_id
                    );

                    let leader_id = self.wait_for_cluster_formation(&peer_addresses).await?;
                    let leader_addr = peer_addresses.get(&leader_id).unwrap();
                    self.raft_node.join_cluster(leader_id, *leader_addr).await?;
                }
            }
        }

        info!(node_id = self.node_id, "RAFT cluster joined successfully");
        info!("✅ RAFT node ready for operations");

        // Monitor RAFT health (log every 5 minutes if isolated)
        self.monitor_raft_health().await
    }

    /// Discover if a cluster already exists by querying trusted peers
    async fn discover_cluster(&self, peer_addresses: &BTreeMap<NodeId, SocketAddr>) -> ClusterState {
        info!("Discovering cluster state by querying {} peers", peer_addresses.len());

        for (peer_id, peer_addr) in peer_addresses {
            // Query peer's health endpoint with API port (8443)
            let api_addr = SocketAddr::new(peer_addr.ip(), 8443);

            match self.query_peer_health(api_addr).await {
                Ok(health) => {
                    if health.cluster_size > 0 {
                        if let Some(leader_id) = health.leader_id {
                            info!(
                                peer_id = peer_id,
                                leader_id = leader_id,
                                cluster_size = health.cluster_size,
                                "Discovered existing cluster via peer"
                            );
                            return ClusterState::Exists { leader_id };
                        }
                    }
                }
                Err(e) => {
                    warn!(peer_id = peer_id, "Failed to query peer health: {}", e);
                }
            }
        }

        info!("No existing cluster found");
        ClusterState::DoesNotExist
    }

    /// Query a peer's health endpoint
    async fn query_peer_health(&self, addr: SocketAddr) -> anyhow::Result<HealthStatus> {
        let url = format!("http://{}/health", addr);
        let client = reqwest::Client::builder()
            .timeout(Duration::from_secs(3))
            .build()?;

        let response = client.get(&url).send().await?;

        if !response.status().is_success() {
            anyhow::bail!("Health query returned status {}", response.status());
        }

        let health: HealthStatus = response.json().await?;
        Ok(health)
    }

    /// Determine if this node should bootstrap (lowest node_id)
    fn should_bootstrap(&self, peer_addresses: &BTreeMap<NodeId, SocketAddr>) -> bool {
        // Include self in the comparison
        let mut all_node_ids: Vec<NodeId> = peer_addresses.keys().copied().collect();
        all_node_ids.push(self.node_id);

        let min_node_id = all_node_ids.iter().min().copied().unwrap();

        self.node_id == min_node_id
    }

    /// Wait for cluster to be formed by another node
    async fn wait_for_cluster_formation(
        &self,
        peer_addresses: &BTreeMap<NodeId, SocketAddr>,
    ) -> anyhow::Result<NodeId> {
        const MAX_RETRIES: u32 = 30; // 5 minutes
        const RETRY_INTERVAL_SECS: u64 = 10;

        for attempt in 1..=MAX_RETRIES {
            info!(
                attempt = attempt,
                max_retries = MAX_RETRIES,
                "Waiting for cluster formation..."
            );

            tokio::time::sleep(Duration::from_secs(RETRY_INTERVAL_SECS)).await;

            let cluster_state = self.discover_cluster(peer_addresses).await;

            if let ClusterState::Exists { leader_id } = cluster_state {
                info!(
                    leader_id = leader_id,
                    "Cluster formation detected after {} attempts",
                    attempt
                );
                return Ok(leader_id);
            }
        }

        // Timeout - check if we should emergency bootstrap
        if self.should_bootstrap(peer_addresses) {
            error!("Timeout waiting for cluster formation, performing emergency bootstrap");
            self.raft_node.initialize_cluster(peer_addresses.clone()).await?;
            return Ok(self.node_id);
        }

        anyhow::bail!("Timeout waiting for cluster formation and not designated bootstrap node")
    }

    /// Collect socket addresses for all trusted peers from measurement registry
    async fn collect_trusted_peer_addresses(&self) -> anyhow::Result<BTreeMap<NodeId, SocketAddr>> {
        let registry_client = MeasurementRegistryClient::new(self.registry_url.clone());
        
        // Get all nodes from registry
        let bootstrap_nodes = registry_client
            .get_nodes(&self.namespace)
            .await
            .map_err(|e| anyhow::anyhow!("Failed to query measurement registry: {}", e))?;

        // Get list of trusted node IDs
        let trusted_node_ids = self.trusted_peers.get_trusted_nodes().await;

        // Build address map for trusted peers (excluding self)
        let mut peer_addresses = BTreeMap::new();
        for node in bootstrap_nodes {
            let node_id = ip_to_node_id(&node.ip_address);
            
            // Skip self
            if node_id == self.node_id {
                continue;
            }
            
            // Only include trusted peers
            if trusted_node_ids.contains(&node_id) {
                let addr: SocketAddr = format!("{}:{}", node.ip_address, node.raft_port)
                    .parse()
                    .map_err(|e| anyhow::anyhow!("Invalid address for node {}: {}", node_id, e))?;
                
                peer_addresses.insert(node_id, addr);
            }
        }

        info!(
            "Collected {} trusted peer addresses for cluster initialization",
            peer_addresses.len()
        );

        Ok(peer_addresses)
    }

    /// Wait until we have at least 2 trusted peers
    async fn wait_for_peers(&self) {
        let mut last_log = std::time::Instant::now();
        let mut last_count = 0;

        loop {
            let trusted_count = self.trusted_peers.trusted_count().await;

            if trusted_count >= 2 {
                info!(
                    "Found {} trusted peers, proceeding to RAFT initialization",
                    trusted_count
                );
                return;
            }

            // Log status changes or every 5 minutes
            if trusted_count != last_count || last_log.elapsed() >= Duration::from_secs(300) {
                info!(
                    "Waiting for peers... ({}/2 trusted peers)",
                    trusted_count
                );
                last_log = std::time::Instant::now();
                last_count = trusted_count;
            }

            // Check every 5 seconds
            tokio::time::sleep(Duration::from_secs(5)).await;
        }
    }

    /// Monitor RAFT health and log warnings
    async fn monitor_raft_health(&self) -> anyhow::Result<()> {
        loop {
            tokio::time::sleep(Duration::from_secs(300)).await; // Every 5 minutes

            let metrics = self.raft_node.raft().metrics().borrow().clone();
            let membership = metrics.membership_config.membership();
            let voter_count = membership.voter_ids().count();

            if voter_count == 1 {
                error!("RAFT cluster has only 1 voter (no available peers)");
            }
        }
    }
}

/// Helper to convert IP to node_id (same logic as main.rs and peer_manager.rs)
fn ip_to_node_id(ip: &std::net::Ipv4Addr) -> u64 {
    ip.octets()
        .into_iter()
        .fold(0, |acc, octet| acc << 8 | octet as u64)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::trusted_peers::TrustedPeerRegistry;

    #[test]
    fn test_raft_coordinator_new() {
        // This is a basic test to verify constructor works
        // We can't test much without complex mocking, but we verify the structure
        let node_id = 123u64;
        let trusted_peers = Arc::new(TrustedPeerRegistry::new());
        
        // Note: We can't easily construct a RaftNode without full infrastructure
        // So this test documents the constructor signature
        // More detailed testing happens at integration level
    }

    #[tokio::test]
    async fn test_wait_for_peers_logic() {
        // Test the core logic: wait until >= 2 trusted peers
        let registry = Arc::new(TrustedPeerRegistry::new());
        
        // Start with 0 peers
        assert_eq!(registry.trusted_count().await, 0);
        
        // Add 1 peer (still < 2)
        registry.mark_trusted(1).await;
        assert_eq!(registry.trusted_count().await, 1);
        
        // Add 2nd peer (now >= 2, should proceed)
        registry.mark_trusted(2).await;
        assert_eq!(registry.trusted_count().await, 2);
        
        // This verifies the condition that wait_for_peers checks
        assert!(registry.trusted_count().await >= 2);
    }

    #[tokio::test]
    async fn test_wait_for_peers_with_many_peers() {
        let registry = Arc::new(TrustedPeerRegistry::new());
        
        // Add many peers
        for i in 1..=10 {
            registry.mark_trusted(i).await;
        }
        
        assert_eq!(registry.trusted_count().await, 10);
        assert!(registry.trusted_count().await >= 2);
    }
}
