//! Type definitions for RAFT consensus

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::io::Cursor;
use std::net::SocketAddr;

pub type NodeId = u64;

use crate::guardian_state::{ClusterRequest, ClusterResponse};

openraft::declare_raft_types!(
    pub TypeConfig:
        D = ClusterRequest,
        R = ClusterResponse,
        Node = openraft::BasicNode,
);

pub type Raft = openraft::Raft<TypeConfig>;

pub mod typ {
    use openraft::BasicNode;
    use crate::NodeId;

    pub type RaftError<E = openraft::error::Infallible> = openraft::error::RaftError<NodeId, E>;
    pub type RPCError<E = openraft::error::Infallible> =
        openraft::error::RPCError<NodeId, BasicNode, RaftError<E>>;
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClusterConfig {
    pub node_id: NodeId,
    pub raft_address: SocketAddr,
    pub api_address: SocketAddr,
    pub seed_nodes: BTreeMap<NodeId, SocketAddr>,
    pub measurement_registry_url: String,
    pub measurement_namespace: String,
}

impl Default for ClusterConfig {
    fn default() -> Self {
        Self {
            node_id: 1,
            raft_address: "0.0.0.0:8444".parse().unwrap(),
            api_address: "0.0.0.0:8443".parse().unwrap(),
            seed_nodes: BTreeMap::new(),
            measurement_registry_url: common::config::MEASUREMENT_REGISTRY_URL.to_string(),
            measurement_namespace: "guardian-cluster".to_string(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct JoinRequest {
    pub node_id: NodeId,
    pub raft_address: SocketAddr,
    pub attestation: attestation::TdxAttestation,
    pub nonce: Vec<u8>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClusterStatus {
    pub leader: Option<NodeId>,
    pub nodes: BTreeMap<NodeId, NodeInfo>,
    pub term: u64,
    pub healthy: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NodeInfo {
    pub node_id: NodeId,
    pub raft_address: SocketAddr,
    pub reachable: bool,
    pub last_seen: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NonceRequest {
    pub node_id: NodeId,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NonceResponse {
    pub nonce: Vec<u8>,
    pub timestamp: u64,
}
