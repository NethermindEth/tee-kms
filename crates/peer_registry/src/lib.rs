//! Peer registry utilities for TEE-based distributed systems.
//!
//! This crate provides generic, reusable components for managing peer
//! trust and attestation in TDX-based clusters:
//!
//! - **Types**: Core types like `NodeId`, `PeerState`, `BootstrapNode`
//! - **Blacklist**: IP-based blacklisting for failed attestations
//! - **Measurement**: Client for querying measurement registry
//! - **Verifier**: TDX attestation verification logic
//!
//! # Architecture
//!
//! This crate is intentionally generic and does NOT manage the actual
//! trusted peer set. The `TrustedPeerRegistry` (which determines cluster
//! membership) lives in the service-specific crate (e.g., `guardian`).
//!
//! ```text
//! peer_registry (this crate)
//! ├── Types & state machine
//! ├── IP blacklist
//! ├── Measurement registry client
//! └── Verification logic
//!
//! guardian/consensus (service crates)
//! └── TrustedPeerRegistry (uses peer_registry)
//! ```
//!
//! # Usage
//!
//! ```ignore
//! use peer_registry::{
//!     IPBlacklist, MeasurementRegistryClient, verify_peer,
//!     NodeId, PeerState, BootstrapNode,
//! };
//! use std::time::Duration;
//!
//! // Create components
//! let blacklist = IPBlacklist::new(Duration::from_secs(86400));
//! let registry = MeasurementRegistryClient::new("http://registry:9000".to_string());
//!
//! // Verify a peer
//! let result = verify_peer(
//!     &registry,
//!     "guardian",
//!     node_id,
//!     &peer_ip,
//!     8443,
//! ).await;
//!
//! match result {
//!     Ok(verification) => {
//!         // Peer verified - add to trusted set
//!     }
//!     Err(e) if e.should_blacklist() => {
//!         blacklist.add(peer_ip.into(), e.to_string());
//!     }
//!     Err(e) if e.is_transient() => {
//!         // Retry later
//!     }
//!     Err(e) => {
//!         // Log and skip
//!     }
//! }
//! ```

#![warn(missing_docs)]
#![forbid(unsafe_code)]

pub mod blacklist;
pub mod cache;
pub mod error;
pub mod measurement;
pub mod types;
pub mod verifier;

// Re-export main types for convenience
pub use blacklist::IPBlacklist;
pub use cache::{
    compute_measurement_id, compute_platform_id, CacheStats, DiscoverySource, MeasurementId,
    NodeKey, PeerMetadata, PeerMetadataCache, PlatformId, RecordResult, TdxInfo,
};
pub use error::{MeasurementRegistryError, PeerRegistryError, Result, VerificationError};
pub use measurement::MeasurementRegistryClient;
pub use types::{
    ip_to_node_id, node_id_to_ip, BlacklistReason, BootstrapNode, NodeDiscoveryResponse, NodeId,
    PeerState, RevokedReason,
};
pub use verifier::{verify_peer, AttestationResponse, RtmrStateResponse, VerificationResult};
