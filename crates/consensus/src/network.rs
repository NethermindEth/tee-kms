//! Network layer for RAFT RPC communication

use crate::error::{ConsensusError, ConsensusResult};
use crate::types::{typ, JoinRequest, NodeId, NonceRequest, NonceResponse, TypeConfig};
use openraft::error::{InstallSnapshotError, NetworkError, Unreachable};
use openraft::network::{RPCOption, RaftNetwork, RaftNetworkFactory};
use openraft::raft::{
    AppendEntriesRequest, AppendEntriesResponse, InstallSnapshotRequest, InstallSnapshotResponse,
    VoteRequest, VoteResponse,
};
use openraft::BasicNode;
use serde::de::DeserializeOwned;
use serde::Serialize;
use std::collections::BTreeMap;
use std::net::SocketAddr;
use std::sync::Arc;
use tokio::sync::RwLock;
use tracing::debug;

/// RAFT network router for RPC communication
///
/// The Router maintains the cluster topology (node id -> address mapping)
/// and provides RPC communication to other nodes via HTTP.
///
/// Router is internally Arc'd and cheap to clone - all clones share
/// the same node address map.
#[derive(Clone)]
pub struct Router {
    nodes: Arc<RwLock<BTreeMap<NodeId, SocketAddr>>>,
    trusted_peers: Option<Arc<crate::trusted_peers::TrustedPeerRegistry>>,
    /// Reusable HTTP client with connection pooling
    http_client: reqwest::Client,
}

impl Router {
    pub fn new() -> Self {
        Self {
            nodes: Arc::new(RwLock::new(BTreeMap::new())),
            trusted_peers: None,
            http_client: reqwest::Client::builder()
                .timeout(std::time::Duration::from_secs(10))
                .connect_timeout(std::time::Duration::from_secs(5))
                .pool_max_idle_per_host(10)
                .build()
                .expect("Failed to create HTTP client"),
        }
    }

    pub fn with_trusted_peers(trusted_peers: Arc<crate::trusted_peers::TrustedPeerRegistry>) -> Self {
        Self {
            nodes: Arc::new(RwLock::new(BTreeMap::new())),
            trusted_peers: Some(trusted_peers),
            http_client: reqwest::Client::builder()
                .timeout(std::time::Duration::from_secs(10))
                .connect_timeout(std::time::Duration::from_secs(5))
                .pool_max_idle_per_host(10)
                .build()
                .expect("Failed to create HTTP client"),
        }
    }

    pub async fn add_node(&self, node_id: NodeId, address: SocketAddr) {
        self.nodes.write().await.insert(node_id, address);
    }

    pub async fn remove_node(&self, node_id: NodeId) {
        self.nodes.write().await.remove(&node_id);
    }

    async fn send_rpc<Req, Resp, Err>(
        &self,
        target: NodeId,
        target_node: &BasicNode,
        uri: &str,
        req: Req,
    ) -> Result<Resp, openraft::error::RPCError<NodeId, BasicNode, Err>>
    where
        Req: Serialize,
        Err: std::error::Error + DeserializeOwned,
        Resp: DeserializeOwned,
    {
        // Check if target peer is trusted (security boundary)
        if let Some(trusted_peers) = &self.trusted_peers {
            if !trusted_peers.is_trusted(target).await {
                debug!("Blocking RPC to untrusted peer: {}", target);
                return Err(openraft::error::RPCError::Unreachable(Unreachable::new(
                    &std::io::Error::new(std::io::ErrorKind::PermissionDenied, "Peer not trusted"),
                )));
            }
        }

        let url = format!("http://{}/{}", target_node.addr, uri);
        debug!("send_rpc to url: {}", url);

        let resp = self.http_client.post(&url).json(&req).send().await.map_err(|e| {
            if e.is_connect() {
                return openraft::error::RPCError::Unreachable(Unreachable::new(&e));
            }
            openraft::error::RPCError::Network(NetworkError::new(&e))
        })?;

        // Check HTTP status code
        if !resp.status().is_success() {
            let status = resp.status();
            let body = resp.text().await.unwrap_or_default();
            tracing::error!(
                target = target,
                uri = uri,
                status = %status,
                body = %body,
                "RPC request failed with non-2xx status"
            );
            return Err(openraft::error::RPCError::Network(NetworkError::new(
                &std::io::Error::new(
                    std::io::ErrorKind::Other,
                    format!("HTTP {}: {}", status, body),
                ),
            )));
        }

        // Deserialize response directly (not wrapped in Result)
        // The HTTP handlers return responses directly, not Result<Response, Error>
        let res: Resp = resp.json().await.map_err(|e| {
            tracing::error!(
                target = target,
                uri = uri,
                error = %e,
                "Failed to deserialize RPC response"
            );
            openraft::error::RPCError::Network(NetworkError::new(&e))
        })?;

        Ok(res)
    }

    pub async fn send_join_request(
        &self,
        leader: NodeId,
        request: JoinRequest,
    ) -> ConsensusResult<()> {
        let nodes = self.nodes.read().await;
        let addr = nodes
            .get(&leader)
            .ok_or_else(|| ConsensusError::NodeNotFound(format!("Node {} not found", leader)))?;

        let url = format!("http://{}/raft/join", addr);

        let response = self.http_client
            .post(&url)
            .json(&request)
            .send()
            .await
            .map_err(|e| ConsensusError::Network(format!("Failed to send join request: {}", e)))?;

        if !response.status().is_success() {
            return Err(ConsensusError::InvalidJoinRequest(format!(
                "Join request failed: status {}",
                response.status()
            )));
        }

        Ok(())
    }

    pub async fn request_nonce(
        &self,
        leader: NodeId,
        node_id: NodeId,
    ) -> ConsensusResult<NonceResponse> {
        let nodes = self.nodes.read().await;
        let addr = nodes
            .get(&leader)
            .ok_or_else(|| ConsensusError::NodeNotFound(format!("Node {} not found", leader)))?;

        let request = NonceRequest { node_id };
        let url = format!("http://{}/raft/nonce", addr);
        let client = reqwest::Client::new();

        let response = client
            .post(&url)
            .json(&request)
            .send()
            .await
            .map_err(|e| ConsensusError::Network(format!("Failed to request nonce: {}", e)))?;

        if !response.status().is_success() {
            return Err(ConsensusError::Network(format!(
                "Nonce request failed: status {}",
                response.status()
            )));
        }

        response
            .json()
            .await
            .map_err(|e| ConsensusError::Network(format!("Failed to parse nonce response: {}", e)))
    }
}

impl Default for Router {
    fn default() -> Self {
        Self::new()
    }
}

impl RaftNetworkFactory<TypeConfig> for Router {
    type Network = Connection;

    async fn new_client(&mut self, target: NodeId, node: &BasicNode) -> Self::Network {
        Connection {
            owner: self.clone(),
            target,
            target_node: node.clone(),
        }
    }
}

pub struct Connection {
    owner: Router,
    target: NodeId,
    target_node: BasicNode,
}

impl RaftNetwork<TypeConfig> for Connection {
    async fn append_entries(
        &mut self,
        req: AppendEntriesRequest<TypeConfig>,
        _option: RPCOption,
    ) -> Result<AppendEntriesResponse<NodeId>, typ::RPCError> {
        self.owner
            .send_rpc(self.target, &self.target_node, "raft-append", req)
            .await
    }

    async fn install_snapshot(
        &mut self,
        req: InstallSnapshotRequest<TypeConfig>,
        _option: RPCOption,
    ) -> Result<InstallSnapshotResponse<NodeId>, typ::RPCError<InstallSnapshotError>> {
        self.owner
            .send_rpc(self.target, &self.target_node, "raft-snapshot", req)
            .await
    }

    async fn vote(
        &mut self,
        req: VoteRequest<NodeId>,
        _option: RPCOption,
    ) -> Result<VoteResponse<NodeId>, typ::RPCError> {
        self.owner
            .send_rpc(self.target, &self.target_node, "raft-vote", req)
            .await
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_router_new() {
        let router = Router::new();
        // Router should be empty initially
        assert_eq!(router.nodes.try_read().unwrap().len(), 0);
    }

    #[test]
    fn test_router_default() {
        let router = Router::default();
        assert_eq!(router.nodes.try_read().unwrap().len(), 0);
    }

    #[test]
    fn test_router_clone() {
        let router = Router::new();
        let cloned = router.clone();
        // Both should share the same underlying Arc
        assert_eq!(
            Arc::as_ptr(&router.nodes),
            Arc::as_ptr(&cloned.nodes)
        );
    }

    #[tokio::test]
    async fn test_add_node() {
        let router = Router::new();
        let addr: SocketAddr = "192.168.1.1:8444".parse().unwrap();
        
        router.add_node(1, addr).await;
        let nodes = router.nodes.read().await;
        assert_eq!(nodes.len(), 1);
        assert_eq!(nodes.get(&1), Some(&addr));
    }

    #[tokio::test]
    async fn test_add_multiple_nodes() {
        let router = Router::new();
        let addr1: SocketAddr = "192.168.1.1:8444".parse().unwrap();
        let addr2: SocketAddr = "192.168.1.2:8444".parse().unwrap();
        let addr3: SocketAddr = "192.168.1.3:8444".parse().unwrap();
        
        router.add_node(1, addr1).await;
        router.add_node(2, addr2).await;
        router.add_node(3, addr3).await;
        
        let nodes = router.nodes.read().await;
        assert_eq!(nodes.len(), 3);
        assert_eq!(nodes.get(&1), Some(&addr1));
        assert_eq!(nodes.get(&2), Some(&addr2));
        assert_eq!(nodes.get(&3), Some(&addr3));
    }

    #[tokio::test]
    async fn test_add_node_updates_existing() {
        let router = Router::new();
        let addr1: SocketAddr = "192.168.1.1:8444".parse().unwrap();
        let addr2: SocketAddr = "192.168.1.2:9999".parse().unwrap();
        
        router.add_node(1, addr1).await;
        router.add_node(1, addr2).await; // Update same node
        
        let nodes = router.nodes.read().await;
        assert_eq!(nodes.len(), 1);
        assert_eq!(nodes.get(&1), Some(&addr2)); // Should have new address
    }

    #[tokio::test]
    async fn test_remove_node() {
        let router = Router::new();
        let addr: SocketAddr = "192.168.1.1:8444".parse().unwrap();
        
        router.add_node(1, addr).await;
        router.remove_node(1).await;
        
        let nodes = router.nodes.read().await;
        assert_eq!(nodes.len(), 0);
    }

    #[tokio::test]
    async fn test_remove_nonexistent_node() {
        let router = Router::new();
        
        // Removing non-existent node should not panic
        router.remove_node(999).await;
        
        let nodes = router.nodes.read().await;
        assert_eq!(nodes.len(), 0);
    }

    #[tokio::test]
    async fn test_concurrent_access() {
        let router = Router::new();
        let router1 = router.clone();
        let router2 = router.clone();
        
        let addr1: SocketAddr = "192.168.1.1:8444".parse().unwrap();
        let addr2: SocketAddr = "192.168.1.2:8444".parse().unwrap();
        
        // Spawn concurrent tasks
        let h1 = tokio::spawn(async move {
            router1.add_node(1, addr1).await;
        });
        
        let h2 = tokio::spawn(async move {
            router2.add_node(2, addr2).await;
        });
        
        h1.await.unwrap();
        h2.await.unwrap();
        
        let nodes = router.nodes.read().await;
        assert_eq!(nodes.len(), 2);
    }

    #[tokio::test]
    async fn test_node_not_found_error() {
        let router = Router::new();
        let request = JoinRequest {
            node_id: 1,
            raft_address: "127.0.0.1:8444".parse().unwrap(),
            attestation: attestation::TdxAttestation {
                quote: vec![],
                rtmr_state: attestation::RtmrState {
                    rtmr0: [0u8; 48],
                    rtmr1: [0u8; 48],
                    rtmr2: [0u8; 48],
                    rtmr3: [0u8; 48],
                },
                report_data: [0u8; 64],
                timestamp: 0,
            },
            nonce: vec![],
        };
        
        // Try to send join request to non-existent node
        let result = router.send_join_request(999, request).await;
        assert!(result.is_err());
        assert!(matches!(result.unwrap_err(), ConsensusError::NodeNotFound(_)));
    }

    #[tokio::test]
    async fn test_router_with_trusted_peers() {
        let trusted_peers = Arc::new(crate::trusted_peers::TrustedPeerRegistry::new());
        let router = Router::with_trusted_peers(trusted_peers.clone());
        
        // Verify router was created with trusted peers
        assert!(router.trusted_peers.is_some());
        
        // Verify it shares the same Arc
        let router_peers = router.trusted_peers.as_ref().unwrap();
        
        // Add a peer to the registry
        trusted_peers.mark_trusted(123).await;
        
        // Verify the router sees it (shared Arc)
        assert!(router_peers.is_trusted(123).await);
    }

    #[tokio::test]
    async fn test_router_without_trusted_peers() {
        let router = Router::new();
        
        // Verify router was created without trusted peers
        assert!(router.trusted_peers.is_none());
    }

    #[tokio::test]
    async fn test_trust_check_untrusted_peer() {
        let trusted_peers = Arc::new(crate::trusted_peers::TrustedPeerRegistry::new());
        
        // Node 999 is NOT trusted
        assert!(!trusted_peers.is_trusted(999).await);
        
        // This is what send_rpc checks before sending
        // If false, it returns Unreachable error
    }

    #[tokio::test]
    async fn test_trust_check_trusted_peer() {
        let trusted_peers = Arc::new(crate::trusted_peers::TrustedPeerRegistry::new());
        
        // Mark node 123 as trusted
        trusted_peers.mark_trusted(123).await;
        
        // Verify trust check passes
        assert!(trusted_peers.is_trusted(123).await);
        
        // This is what send_rpc checks before sending
        // If true, it proceeds to HTTP request
    }

    #[tokio::test]
    async fn test_trust_check_without_registry() {
        let router = Router::new(); // No trusted peers registry
        
        // Verify router has no trust registry
        assert!(router.trusted_peers.is_none());
        
        // When None, send_rpc skips trust check
    }

    #[tokio::test]
    async fn test_trust_revocation() {
        let trusted_peers = Arc::new(crate::trusted_peers::TrustedPeerRegistry::new());
        
        // Initially trust node 123
        trusted_peers.mark_trusted(123).await;
        assert!(trusted_peers.is_trusted(123).await);
        
        // Revoke trust
        trusted_peers.revoke_trust(123).await;
        assert!(!trusted_peers.is_trusted(123).await);
        
        // After revocation, send_rpc should block this peer
    }

    #[tokio::test]
    async fn test_router_clone_shares_trusted_peers() {
        let trusted_peers = Arc::new(crate::trusted_peers::TrustedPeerRegistry::new());
        let router1 = Router::with_trusted_peers(trusted_peers.clone());
        let router2 = router1.clone();
        
        // Add peer via original router's registry
        trusted_peers.mark_trusted(456).await;
        
        // Both routers should see the same peer (shared Arc)
        assert!(router1.trusted_peers.as_ref().unwrap().is_trusted(456).await);
        assert!(router2.trusted_peers.as_ref().unwrap().is_trusted(456).await);
    }
}


