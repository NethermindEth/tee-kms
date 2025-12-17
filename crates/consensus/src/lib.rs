//! RAFT consensus with TDX attestation-based admission

pub mod attestation_hook;
pub mod error;
pub mod guardian_state;
pub mod metrics;
pub mod network;
pub mod raft_node;
pub mod storage;
pub mod types;

pub use error::{ConsensusError, ConsensusResult};
pub use raft_node::RaftNode;
pub use types::{ClusterConfig, ClusterStatus, JoinRequest, NodeId};

pub const RAFT_RPC_PORT: u16 = 8444;
