//! RAFT consensus with TDX attestation-based admission.
//!
//! # Architecture
//!
//! The consensus module implements a clean separation between:
//! - **Attestation** (handled by `PeerAttestationManager` and `TrustedPeerRegistry`)
//! - **Consensus** (handled by `RaftNode` via OpenRaft)
//!
//! The RAFT layer is intentionally attestation-agnostic. It relies on `Router`
//! to block RPC to untrusted peers, making them appear as "unreachable" to OpenRaft.
//!
//! See `docs/bootstrap_sequence.md` for the full cluster formation protocol.

pub mod attestation_hook;
pub mod error;
pub mod guardian_state;
pub mod ip_blacklist;
pub mod keypair;
pub mod metrics;
pub mod network;
pub mod peer_cache;
pub mod peer_gossip;
pub mod peer_manager;
pub mod raft_api_server;
pub mod raft_coordinator;
pub mod raft_node;
pub mod storage;
pub mod trusted_peers;
pub mod types;

pub use attestation_hook::{BootstrapNode, MeasurementRegistryClient};
pub use error::{ConsensusError, ConsensusResult, PeerVerificationError, PeerVerificationResult};
pub use ip_blacklist::IPBlacklist;
pub use keypair::NodeKeypair;
pub use peer_cache::{
    CacheStats, DiscoverySource, MeasurementId, NodeKey, PeerMetadata, PeerMetadataCache,
    PlatformId, RecordResult, TdxInfo,
};
pub use peer_gossip::{GossipConfig, GossipedPeerCache, PeerGossipManager};
pub use peer_manager::{ip_to_node_id, PeerAttestationManager};
pub use raft_api_server::{start_raft_api_server, RaftApiState};
pub use raft_coordinator::RaftCoordinator;
pub use raft_node::RaftNode;
pub use trusted_peers::{AttestationResult, TrustedPeerRegistry};
pub use types::{ClusterConfig, NodeId};

pub const RAFT_RPC_PORT: u16 = 8444;
