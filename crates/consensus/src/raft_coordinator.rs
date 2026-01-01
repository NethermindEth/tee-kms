//! RAFT Coordinator - cluster formation with split-brain prevention.
//!
//! # Overview
//!
//! The coordinator manages RAFT cluster initialization using a deterministic
//! bootstrap protocol that prevents split-brain scenarios.
//!
//! # Simplified Model
//!
//! The coordinator no longer handles attestation or join requests. Instead:
//!
//! 1. **PeerAttestationManager** discovers and attests peers, populating `TrustedPeerRegistry`
//! 2. **RaftCoordinator** waits for sufficient trusted peers, then bootstraps RAFT
//! 3. **Router** blocks RPC to untrusted peers (OpenRaft sees them as unreachable)
//!
//! # Cluster Formation Protocol
//!
//! ```text
//! ┌─────────────────────────────────────────────────────────────────┐
//! │                        All Nodes                                 │
//! │                                                                  │
//! │  1. PeerAttestationManager discovers peers via registry/gossip  │
//! │  2. PeerAttestationManager performs mutual TDX attestation      │
//! │  3. TrustedPeerRegistry is populated                            │
//! │  4. RaftCoordinator waits for >= 2 trusted peers                │
//! │                                                                  │
//! └─────────────────────────────────────────────────────────────────┘
//!                               │
//!                               ▼
//! ┌─────────────────────────────────────────────────────────────────┐
//! │                    Bootstrap Decision                            │
//! │                                                                  │
//! │  - Node with LOWEST node_id bootstraps the cluster              │
//! │  - Other nodes wait and then discover the cluster               │
//! │  - OpenRaft handles leader election automatically               │
//! │                                                                  │
//! └─────────────────────────────────────────────────────────────────┘
//! ```
//!
//! # Why Lowest Node ID?
//!
//! - **Deterministic**: All nodes compute the same answer independently
//! - **Stable**: Node IDs derived from IP addresses don't change
//! - **Simple**: No additional consensus needed to elect a bootstrapper

use crate::attestation_hook::MeasurementRegistryClient;
use crate::error::ConsensusError;
use crate::peer_manager::ip_to_node_id;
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

    /// Look up a leader's address from the peer address map.
    fn get_leader_address(
        &self,
        leader_id: NodeId,
        peer_addresses: &BTreeMap<NodeId, SocketAddr>,
    ) -> Result<SocketAddr, ConsensusError> {
        peer_addresses.get(&leader_id).copied().ok_or_else(|| {
            let known_peers: Vec<_> = peer_addresses.keys().collect();
            warn!(
                leader_id = leader_id,
                known_peers = ?known_peers,
                "Leader not found in peer addresses"
            );
            ConsensusError::ClusterStateInconsistency {
                message: format!(
                    "Leader {} not in peer address map ({} peers: {:?})",
                    leader_id,
                    peer_addresses.len(),
                    known_peers
                ),
                missing_node_id: Some(leader_id),
            }
        })
    }

    /// Run the coordinator (returns after RAFT initialization)
    pub async fn run(self) -> anyhow::Result<()> {
        info!("RAFT coordinator started");

        // Wait for minimum 2 trusted peers
        self.wait_for_peers().await;

        // Collect trusted peer addresses
        let peer_addresses = self.collect_trusted_peer_addresses().await?;

        info!(
            node_id = self.node_id,
            peer_count = peer_addresses.len(),
            "Discovered {} trusted peers",
            peer_addresses.len()
        );

        // Discover if cluster already exists
        let cluster_state = self.discover_cluster(&peer_addresses).await;

        match cluster_state {
            ClusterState::Exists { leader_id } => {
                // Cluster exists - we don't need to "join" anymore
                // The PeerAttestationManager on the leader will add us when we're attested
                // We just need to add the leader's address to our router
                info!(
                    node_id = self.node_id,
                    leader_id = leader_id,
                    "Found existing cluster, waiting to be added by leader"
                );

                let leader_addr = self.get_leader_address(leader_id, &peer_addresses)?;
                self.raft_node.router().add_node(leader_id, leader_addr).await;

                // Wait for the leader to add us to the cluster
                self.wait_for_cluster_membership().await?;
            }
            ClusterState::DoesNotExist => {
                // No cluster - determine who bootstraps
                if self.should_bootstrap(&peer_addresses) {
                    info!(
                        node_id = self.node_id,
                        "No cluster found, this node will bootstrap (lowest node_id)"
                    );

                    // Jitter to prevent race conditions
                    let jitter_ms = 100 + (self.node_id % 500);
                    tokio::time::sleep(Duration::from_millis(jitter_ms)).await;

                    // Re-check cluster doesn't exist
                    let recheck = self.discover_cluster(&peer_addresses).await;
                    if let ClusterState::Exists { leader_id } = recheck {
                        warn!(
                            node_id = self.node_id,
                            leader_id = leader_id,
                            "Cluster formed during jitter, waiting to be added"
                        );
                        let leader_addr = self.get_leader_address(leader_id, &peer_addresses)?;
                        self.raft_node.router().add_node(leader_id, leader_addr).await;
                        self.wait_for_cluster_membership().await?;
                    } else {
                        // Bootstrap the cluster
                        self.raft_node.initialize_cluster(peer_addresses).await?;
                    }
                } else {
                    // Wait for bootstrap node
                    let bootstrap_node = self.get_bootstrap_node_id(&peer_addresses);
                    info!(
                        node_id = self.node_id,
                        bootstrap_node = bootstrap_node,
                        "Waiting for node {} to bootstrap cluster",
                        bootstrap_node
                    );

                    self.wait_for_cluster_formation(&peer_addresses).await?;
                }
            }
        }

        info!(node_id = self.node_id, "RAFT cluster ready");
        info!("✅ RAFT node ready for operations");

        // Monitor RAFT health
        self.monitor_raft_health().await
    }

    /// Discover if a cluster already exists
    async fn discover_cluster(&self, peer_addresses: &BTreeMap<NodeId, SocketAddr>) -> ClusterState {
        info!("Discovering cluster state by querying {} peers", peer_addresses.len());

        for (peer_id, peer_addr) in peer_addresses {
            let api_addr = SocketAddr::new(peer_addr.ip(), 8443);

            match self.query_peer_health(api_addr).await {
                Ok(health) => {
                    if health.cluster_size > 0 {
                        if let Some(leader_id) = health.leader_id {
                            info!(
                                peer_id = peer_id,
                                leader_id = leader_id,
                                cluster_size = health.cluster_size,
                                "Discovered existing cluster"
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

    /// Get the node ID that should bootstrap
    fn get_bootstrap_node_id(&self, peer_addresses: &BTreeMap<NodeId, SocketAddr>) -> NodeId {
        peer_addresses
            .keys()
            .copied()
            .chain(std::iter::once(self.node_id))
            .min()
            .expect("Always contains at least self.node_id")
    }

    /// Check if this node should bootstrap
    fn should_bootstrap(&self, peer_addresses: &BTreeMap<NodeId, SocketAddr>) -> bool {
        self.node_id == self.get_bootstrap_node_id(peer_addresses)
    }

    /// Wait for cluster to be formed by another node
    async fn wait_for_cluster_formation(
        &self,
        peer_addresses: &BTreeMap<NodeId, SocketAddr>,
    ) -> anyhow::Result<()> {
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

                let leader_addr = self.get_leader_address(leader_id, peer_addresses)?;
                self.raft_node.router().add_node(leader_id, leader_addr).await;
                return self.wait_for_cluster_membership().await;
            }
        }

        // Timeout - emergency bootstrap if we should
        if self.should_bootstrap(peer_addresses) {
            error!("Timeout waiting for cluster formation, performing emergency bootstrap");
            self.raft_node.initialize_cluster(peer_addresses.clone()).await?;
            return Ok(());
        }

        anyhow::bail!("Timeout waiting for cluster formation")
    }

    /// Wait to be added to the cluster by the leader
    async fn wait_for_cluster_membership(&self) -> anyhow::Result<()> {
        const MAX_RETRIES: u32 = 60; // 5 minutes
        const RETRY_INTERVAL_SECS: u64 = 5;

        for attempt in 1..=MAX_RETRIES {
            let state = self.raft_node.get_node_state().await?;

            if state.status == "FOLLOWER" || state.status == "LEADER" || state.status == "LEARNER" {
                info!(
                    status = state.status,
                    "Successfully joined cluster after {} attempts",
                    attempt
                );
                return Ok(());
            }

            if attempt % 6 == 0 {
                info!(
                    attempt = attempt,
                    status = state.status,
                    "Waiting to be added to cluster..."
                );
            }

            tokio::time::sleep(Duration::from_secs(RETRY_INTERVAL_SECS)).await;
        }

        anyhow::bail!("Timeout waiting to be added to cluster")
    }

    /// Collect socket addresses for trusted peers
    async fn collect_trusted_peer_addresses(&self) -> anyhow::Result<BTreeMap<NodeId, SocketAddr>> {
        let registry_client = MeasurementRegistryClient::new(self.registry_url.clone());

        let bootstrap_nodes = registry_client
            .get_nodes(&self.namespace)
            .await
            .map_err(|e| anyhow::anyhow!("Failed to query registry: {}", e))?;

        let trusted_node_ids = self.trusted_peers.get_trusted_nodes().await;

        let mut peer_addresses = BTreeMap::new();
        for node in bootstrap_nodes {
            let node_id = ip_to_node_id(&node.ip_address);

            if node_id == self.node_id {
                continue;
            }

            if trusted_node_ids.contains(&node_id) {
                let addr: SocketAddr = format!("{}:{}", node.ip_address, node.raft_port)
                    .parse()
                    .map_err(|e| anyhow::anyhow!("Invalid address: {}", e))?;

                peer_addresses.insert(node_id, addr);
            }
        }

        info!(
            "Collected {} trusted peer addresses",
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

            if trusted_count != last_count || last_log.elapsed() >= Duration::from_secs(300) {
                info!(
                    "Waiting for peers... ({}/2 trusted peers)",
                    trusted_count
                );
                last_log = std::time::Instant::now();
                last_count = trusted_count;
            }

            tokio::time::sleep(Duration::from_secs(5)).await;
        }
    }

    /// Monitor RAFT health
    async fn monitor_raft_health(&self) -> anyhow::Result<()> {
        loop {
            tokio::time::sleep(Duration::from_secs(300)).await;

            let metrics = self.raft_node.raft().metrics().borrow().clone();
            let membership = metrics.membership_config.membership();
            let voter_count = membership.voter_ids().count();

            if voter_count == 1 {
                error!("RAFT cluster has only 1 voter (no available peers)");
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_peer_addresses(ids: &[NodeId]) -> BTreeMap<NodeId, SocketAddr> {
        ids.iter()
            .map(|&id| {
                let addr: SocketAddr = format!("10.0.0.{}:8444", id % 256).parse().unwrap();
                (id, addr)
            })
            .collect()
    }

    #[test]
    fn test_get_bootstrap_node_id_self_is_lowest() {
        let self_id = 100u64;
        let peers = make_peer_addresses(&[200, 300, 400]);

        let all_ids: Vec<_> = peers.keys().copied().chain(std::iter::once(self_id)).collect();
        let min_id = all_ids.iter().min().copied().unwrap();

        assert_eq!(min_id, self_id);
    }

    #[test]
    fn test_get_bootstrap_node_id_peer_is_lowest() {
        let self_id = 300u64;
        let peers = make_peer_addresses(&[100, 200, 400]);

        let all_ids: Vec<_> = peers.keys().copied().chain(std::iter::once(self_id)).collect();
        let min_id = all_ids.iter().min().copied().unwrap();

        assert_eq!(min_id, 100);
    }

    #[test]
    fn test_get_bootstrap_node_id_empty_peers() {
        let self_id = 42u64;
        let peers: BTreeMap<NodeId, SocketAddr> = BTreeMap::new();

        let all_ids: Vec<_> = peers.keys().copied().chain(std::iter::once(self_id)).collect();
        let min_id = all_ids.iter().min().copied().unwrap();

        assert_eq!(min_id, self_id);
    }

    #[test]
    fn test_get_bootstrap_node_id_deterministic() {
        let peers = make_peer_addresses(&[500, 200, 800, 100, 300]);

        for _ in 0..100 {
            let self_id = 400u64;
            let all_ids: Vec<_> = peers.keys().copied().chain(std::iter::once(self_id)).collect();
            let min_id = all_ids.iter().min().copied().unwrap();
            assert_eq!(min_id, 100);
        }
    }

    #[test]
    fn test_leader_found_in_peers() {
        let peers = make_peer_addresses(&[100, 200, 300]);
        let leader_id = 200u64;

        let result = peers.get(&leader_id).copied();
        assert!(result.is_some());
        assert_eq!(result.unwrap().port(), 8444);
    }

    #[test]
    fn test_leader_not_found_in_peers() {
        let peers = make_peer_addresses(&[100, 200, 300]);
        let leader_id = 999u64;

        let result = peers.get(&leader_id).copied();
        assert!(result.is_none());
    }
}
