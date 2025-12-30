//! Type definitions for RAFT consensus

use serde::{Deserialize, Serialize};
use std::io::Cursor;
use std::net::SocketAddr;

/// Node ID is the IPv4 address packed into a u64
/// Example: 192.168.1.100 -> 3232235876 (0xC0A80164)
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
    pub measurement_registry_url: String,
    pub measurement_namespace: String,
}

impl Default for ClusterConfig {
    fn default() -> Self {
        Self {
            node_id: 1,
            raft_address: "0.0.0.0:8444".parse().unwrap(),
            api_address: "0.0.0.0:8443".parse().unwrap(),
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
pub struct NonceRequest {
    pub node_id: NodeId,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NonceResponse {
    pub nonce: Vec<u8>,
    pub timestamp: u64,
}

/// Node state for health checks
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NodeState {
    /// Node lifecycle state: BOOTSTRAPPING | INVALID | LEARNER | FOLLOWER | CANDIDATE | LEADER
    pub status: String,
    /// Current RAFT term
    pub term: u64,
}

/// Health status for cluster discovery
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HealthStatus {
    /// Node lifecycle state
    pub status: String,
    /// Current RAFT term
    pub term: u64,
    /// Number of nodes in cluster
    pub cluster_size: usize,
    /// Current leader ID (if known)
    #[serde(skip_serializing_if = "Option::is_none")]
    pub leader_id: Option<NodeId>,
}

/// Attestation response from peer (matches guardian API format)
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AttestationResponse {
    /// Base64-encoded TDX quote
    pub quote: String,
    /// RTMR measurements
    pub rtmr_state: RtmrStateResponse,
    /// Report data (hex-encoded)
    pub report_data: String,
    /// Unix timestamp
    pub timestamp: u64,
}

/// RTMR state response from peer
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RtmrStateResponse {
    /// RTMR register 0 (hex-encoded)
    pub rtmr0: String,
    /// RTMR register 1 (hex-encoded)
    pub rtmr1: String,
    /// RTMR register 2 (hex-encoded)
    pub rtmr2: String,
    /// RTMR register 3 (hex-encoded)
    pub rtmr3: String,
}
