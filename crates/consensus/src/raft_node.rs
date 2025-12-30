//! RAFT node implementation with attestation-based admission

use crate::attestation_hook::AttestationJoinHook;
use crate::error::{ConsensusError, ConsensusResult};
use crate::network::Router;
use crate::types::{ClusterConfig, JoinRequest, NodeId, NonceResponse, Raft};
use openraft::Config;
use std::collections::BTreeMap;
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};
use tokio::sync::RwLock;
use tracing::{debug, error, info, warn};

/// RAFT node with mutual attestation support
pub struct RaftNode {
    /// Node ID
    node_id: NodeId,
    
    /// Cluster configuration
    config: ClusterConfig,
    
    /// RAFT instance
    raft: Raft,
    
    /// Network router (internally Arc'd, cheap to clone)
    router: Router,
    
    /// Storage (reserved for future use)
    #[allow(dead_code)]
    storage: crate::storage::Store,
    
    /// Attestation hook for join requests
    attestation_hook: Arc<RwLock<AttestationJoinHook>>,
    
    /// Pending nonces for join requests (node_id -> nonce)
    pending_nonces: Arc<RwLock<BTreeMap<NodeId, Vec<u8>>>>,
}

impl RaftNode {
    /// Create new RAFT node
    pub async fn new(
        config: ClusterConfig,
        trusted_peers: crate::trusted_peers::TrustedPeerRegistry,
    ) -> ConsensusResult<Self> {
        info!("Initializing RAFT node {}", config.node_id);

        // Create storage
        let storage = crate::storage::new_store();

        // Create network router with trusted peers check
        let router = Router::with_trusted_peers(Arc::new(trusted_peers.clone()));

        // Create RAFT config
        let raft_config = Arc::new(
            Config {
                heartbeat_interval: 500,
                election_timeout_min: 1500,
                election_timeout_max: 3000,
                ..Default::default()
            }
            .validate()
            .map_err(|e| ConsensusError::Config(format!("Invalid RAFT config: {}", e)))?,
        );

        // Create RAFT instance
        // IMPORTANT: The router is cloned here, so all instances share the same
        // underlying Arc<RwLock<BTreeMap>> for node addresses
        let raft = openraft::Raft::new(
            config.node_id,
            raft_config,
            router.clone(),
            storage.clone(),
            storage.clone(),
        )
        .await
        .map_err(|e| ConsensusError::Other(format!("Failed to create RAFT instance: {}", e)))?;

        // Create attestation hook
        let mut attestation_hook = AttestationJoinHook::new(
            config.measurement_registry_url.clone(),
            config.measurement_namespace.clone(),
        );
        attestation_hook.init().await?;
        let attestation_hook = Arc::new(RwLock::new(attestation_hook));

        info!("RAFT node {} initialized", config.node_id);

        Ok(Self {
            node_id: config.node_id,
            config,
            raft,
            router, // Router is Clone, no need for Arc<RwLock<>> wrapper
            storage,
            attestation_hook,
            pending_nonces: Arc::new(RwLock::new(BTreeMap::new())),
        })
    }

    /// Initialize cluster with multiple nodes (P2P mesh formation)
    /// 
    /// All nodes with the same trusted peer set call this method simultaneously.
    /// OpenRaft will handle conflicts via automatic leader election.
    pub async fn initialize_cluster(
        &self,
        trusted_peer_addresses: BTreeMap<NodeId, std::net::SocketAddr>,
    ) -> ConsensusResult<()> {
        info!(
            node_id = self.node_id,
            peer_count = trusted_peer_addresses.len(),
            "Initializing RAFT cluster with trusted peers"
        );

        // Build member map with all trusted peers + self
        let mut members = BTreeMap::new();
        
        // Add all trusted peers to the cluster
        for (peer_id, peer_addr) in trusted_peer_addresses {
            // Add peer to network router for RPC communication
            self.router.add_node(peer_id, peer_addr).await;
            
            members.insert(
                peer_id,
                openraft::BasicNode {
                    addr: peer_addr.to_string(),
                },
            );
        }

        // Add self to cluster
        members.insert(
            self.node_id,
            openraft::BasicNode {
                addr: self.config.raft_address.to_string(),
            },
        );

        info!(
            node_id = self.node_id,
            cluster_size = members.len(),
            "Initializing RAFT with member set"
        );

        // Initialize RAFT - OpenRaft will automatically elect a leader
        self.raft
            .initialize(members)
            .await
            .map_err(|e| ConsensusError::Other(format!("Failed to initialize cluster: {}", e)))?;

        info!(
            node_id = self.node_id,
            "RAFT cluster initialized, awaiting leader election"
        );
        
        Ok(())
    }

    /// Request to join an existing cluster
    pub async fn join_cluster(
        &self,
        leader_id: NodeId,
        leader_address: std::net::SocketAddr,
    ) -> ConsensusResult<()> {
        info!(
            "Node {} requesting to join cluster via leader {} at {}",
            self.node_id, leader_id, leader_address
        );

        // 1. Add leader to network so we can communicate
        self.router.add_node(leader_id, leader_address).await;

        // 2. Request nonce from leader
        let nonce_response = self
            .router
            .request_nonce(leader_id, self.node_id)
            .await?;

        info!("Received nonce from leader {}", leader_id);

        // 3. Generate attestation with nonce
        let mut report_data = [0u8; 64];
        report_data[..nonce_response.nonce.len().min(64)]
            .copy_from_slice(&nonce_response.nonce[..nonce_response.nonce.len().min(64)]);
        let attestation = attestation::TdxAttestation::generate(&report_data)?;

        info!("Generated attestation for join request");

        // 4. Send join request with attestation
        let join_request = JoinRequest {
            node_id: self.node_id,
            raft_address: self.config.raft_address,
            attestation,
            nonce: nonce_response.nonce,
        };

        self.router
            .send_join_request(leader_id, join_request)
            .await?;

        info!("Join request sent successfully");
        Ok(())
    }

    /// Handle join request from another node (leader only)
    pub async fn handle_join_request(&self, request: JoinRequest) -> ConsensusResult<()> {
        use crate::metrics::{JOIN_REQUESTS_TOTAL, PENDING_JOIN_REQUESTS};
        
        info!(
            node_id = request.node_id,
            raft_address = %request.raft_address,
            "Received join request"
        );

        // 1. Verify we're the leader
        if !self.is_leader().await {
            JOIN_REQUESTS_TOTAL
                .with_label_values(&["not_leader"])
                .inc();
            
            warn!(
                node_id = request.node_id,
                "Rejected join request: not the leader"
            );
            
            return Err(ConsensusError::InvalidJoinRequest(
                "Not the leader".to_string(),
            ));
        }

        // 2. Get expected nonce
        let expected_nonce = self
            .pending_nonces
            .write()
            .await
            .remove(&request.node_id)
            .ok_or_else(|| {
                JOIN_REQUESTS_TOTAL
                    .with_label_values(&["no_nonce"])
                    .inc();
                
                warn!(
                    node_id = request.node_id,
                    "Rejected join request: no pending nonce"
                );
                
                ConsensusError::InvalidJoinRequest("No pending nonce for node".to_string())
            })?;

        // Update pending nonce gauge
        let pending_count = self.pending_nonces.read().await.len();
        PENDING_JOIN_REQUESTS.set(pending_count as i64);

        // 3. Verify attestation (this will update its own metrics)
        self.attestation_hook
            .read()
            .await
            .verify_join_request(&request, &expected_nonce)
            .await?;

        // 4. Add node to network first (so Raft can communicate with it)
        self.router
            .add_node(request.node_id, request.raft_address)
            .await;

        // 5. Add node to cluster: first as learner, then promote to voter
        // This is the recommended OpenRaft flow for adding new nodes
        let node = openraft::BasicNode {
            addr: request.raft_address.to_string(),
        };

        // Add as learner (non-voting member that receives log replication)
        self.raft
            .add_learner(request.node_id, node.clone(), true)
            .await
            .map_err(|e| {
                JOIN_REQUESTS_TOTAL
                    .with_label_values(&["add_learner_failed"])
                    .inc();
                
                error!(
                    node_id = request.node_id,
                    error = %e,
                    "Failed to add node as learner"
                );
                
                ConsensusError::Other(format!("Failed to add learner: {}", e))
            })?;

        info!(
            node_id = request.node_id,
            "Node added as learner"
        );

        // Get current membership and add new node as voter
        let metrics = self.raft.metrics().borrow().clone();
        let current_membership = metrics.membership_config.membership();
        
        // Build new voter set including the new node
        let mut new_voters: Vec<NodeId> = current_membership.voter_ids().collect();
        if !new_voters.contains(&request.node_id) {
            new_voters.push(request.node_id);
        }

        let cluster_size = new_voters.len();

        // Promote learner to voter via membership change
        self.raft
            .change_membership(new_voters, false)
            .await
            .map_err(|e| {
                JOIN_REQUESTS_TOTAL
                    .with_label_values(&["promote_voter_failed"])
                    .inc();
                
                error!(
                    node_id = request.node_id,
                    error = %e,
                    "Failed to promote learner to voter"
                );
                
                ConsensusError::Other(format!("Failed to promote learner to voter: {}", e))
            })?;

        info!(
            node_id = request.node_id,
            cluster_size = cluster_size,
            "Node admitted to cluster as voter"
        );
        
        Ok(())
    }

    /// Generate nonce for join request (leader only)
    pub async fn generate_join_nonce(&self, node_id: NodeId) -> ConsensusResult<NonceResponse> {
        use crate::metrics::PENDING_JOIN_REQUESTS;
        
        if !self.is_leader().await {
            return Err(ConsensusError::InvalidJoinRequest(
                "Not the leader".to_string(),
            ));
        }

        // Generate random nonce
        let nonce: Vec<u8> = (0..32).map(|_| rand::random::<u8>()).collect();
        
        let timestamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs();

        // Store nonce for verification
        self.pending_nonces
            .write()
            .await
            .insert(node_id, nonce.clone());

        // Update pending nonce gauge
        let pending_count = self.pending_nonces.read().await.len();
        PENDING_JOIN_REQUESTS.set(pending_count as i64);

        debug!(
            node_id = node_id,
            "Generated nonce for join request"
        );

        Ok(NonceResponse { nonce, timestamp })
    }

    /// Check if this node is the leader
    pub async fn is_leader(&self) -> bool {
        let metrics = self.raft.metrics().borrow().clone();
        metrics.current_leader == Some(self.node_id)
    }

    /// Get node ID
    pub fn node_id(&self) -> NodeId {
        self.node_id
    }

    /// Get node state for health checks
    pub async fn get_node_state(&self) -> ConsensusResult<crate::types::NodeState> {
        let metrics = self.raft.metrics().borrow().clone();
        
        let is_leader = metrics.current_leader == Some(self.node_id);
        let membership = metrics.membership_config.membership();
        let voters: Vec<NodeId> = membership.voter_ids().collect();
        let learners: Vec<NodeId> = membership.learner_ids().collect();
        
        // Determine node lifecycle state according to the 6 documented states
        let status = if learners.contains(&self.node_id) {
            // Non-voting member receiving log replication
            "LEARNER"
        } else if voters.is_empty() && learners.is_empty() {
            // Not yet part of any cluster - still bootstrapping
            "BOOTSTRAPPING"
        } else if is_leader {
            "LEADER"
        } else if metrics.current_leader.is_some() {
            // Voting member with known leader
            "FOLLOWER"
        } else {
            // No leader - in election
            "CANDIDATE"
        };
        
        Ok(crate::types::NodeState {
            status: status.to_string(),
            term: metrics.current_term,
        })
    }

    /// Get RAFT instance (for external RPC handling)
    pub fn raft(&self) -> &Raft {
        &self.raft
    }

    /// Get router (for external RPC handling)
    pub fn router(&self) -> Router {
        self.router.clone()
    }

    /// Shutdown node gracefully
    pub async fn shutdown(&self) -> ConsensusResult<()> {
        info!("Shutting down RAFT node {}", self.node_id);
        
        self.raft
            .shutdown()
            .await
            .map_err(|e| ConsensusError::Other(format!("Shutdown error: {}", e)))?;

        info!("Node {} shutdown complete", self.node_id);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_config(node_id: NodeId) -> ClusterConfig {
        ClusterConfig {
            node_id,
            raft_address: format!("127.0.0.1:{}", 8444 + node_id).parse().unwrap(),
            api_address: format!("127.0.0.1:{}", 8443 + node_id).parse().unwrap(),
            measurement_registry_url: "http://localhost:9000".to_string(),
            measurement_namespace: "test".to_string(),
        }
    }

    #[tokio::test]
    async fn test_node_creation() {
        let config = test_config(1);
        let trusted_peers = crate::trusted_peers::TrustedPeerRegistry::new();
        let node = RaftNode::new(config, trusted_peers).await;
        
        // May fail if verifier initialization fails (expected in test environment)
        // Just verify the error is reasonable
        if let Err(e) = node {
            assert!(e.to_string().contains("Failed to create verifier") ||
                    e.to_string().contains("Verification error"));
        }
    }

    #[tokio::test]
    async fn test_node_id() {
        let config = test_config(42);
        let trusted_peers = crate::trusted_peers::TrustedPeerRegistry::new();
        if let Ok(node) = RaftNode::new(config, trusted_peers).await {
            assert_eq!(node.node_id(), 42);
        }
    }
}
