//! Network layer for RAFT RPC communication

use crate::error::{ConsensusError, ConsensusResult};
use crate::types::{typ, JoinRequest, NodeId, NonceRequest, NonceResponse, TypeConfig};
use openraft::error::{InstallSnapshotError, NetworkError, RemoteError, Unreachable};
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
#[derive(Clone, Default)]
pub struct Router {
    nodes: Arc<RwLock<BTreeMap<NodeId, SocketAddr>>>,
}

impl Router {
    pub fn new() -> Self {
        Self::default()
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
        let url = format!("http://{}/{}", target_node.addr, uri);
        debug!("send_rpc to url: {}", url);

        let client = reqwest::Client::new();
        let resp = client.post(&url).json(&req).send().await.map_err(|e| {
            if e.is_connect() {
                return openraft::error::RPCError::Unreachable(Unreachable::new(&e));
            }
            openraft::error::RPCError::Network(NetworkError::new(&e))
        })?;

        let res: Result<Resp, Err> = resp
            .json()
            .await
            .map_err(|e| openraft::error::RPCError::Network(NetworkError::new(&e)))?;

        res.map_err(|e| openraft::error::RPCError::RemoteError(RemoteError::new(target, e)))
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
        let client = reqwest::Client::new();

        let response = client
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
}


