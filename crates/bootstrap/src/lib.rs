//! Guardian bootstrap and peer trust management.
//!
//! This crate provides the trust and attestation infrastructure for the guardian service:
//!
//! - [`TrustedPeerRegistry`]: Thread-safe registry of attested peer node IDs
//! - [`PeerAttestationManager`]: Background service for peer discovery and attestation
//! - [`PeerGossipManager`]: Peer-to-peer advertisement and discovery protocol
//! - [`GuardianNodeApiState`]: HTTP API for peer communication
//!
//! # Architecture
//!
//! ```text
//! ┌─────────────────────────────────────────────────────────────────┐
//! │                        Bootstrap Crate                          │
//! │                                                                  │
//! │  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐ │
//! │  │ TrustedPeer     │  │ PeerAttestation │  │ PeerGossip      │ │
//! │  │ Registry        │◄─│ Manager         │◄─│ Manager         │ │
//! │  └────────┬────────┘  └─────────────────┘  └─────────────────┘ │
//! │           │                     │                 │            │
//! │           │                     │                 │            │
//! │           │          ┌──────────┴─────────────────┘            │
//! │           │          │                                          │
//! │           │          ▼                                          │
//! │           │  ┌─────────────────────────────────────────────┐   │
//! │           │  │         GuardianNodeApi                      │   │
//! │           │  │  /guardian_node/attestation/:nonce           │   │
//! │           │  │  /guardian_node/peers                        │   │
//! │           │  │  /guardian_node/advertise                    │   │
//! │           │  └─────────────────────────────────────────────┘   │
//! │           │                     │                               │
//! │           │                     ▼                               │
//! │           │          ┌─────────────────┐                       │
//! │           │          │ peer_registry   │                       │
//! │           │          │ (verification)  │                       │
//! │           │          └─────────────────┘                       │
//! └───────────┼─────────────────────────────────────────────────────┘
//!             │
//!             ▼
//! ┌─────────────────────────────────────────────────────────────────┐
//! │                       Consensus Crate                           │
//! │                                                                  │
//! │  Router checks GuardianTrustedPeerSet before each RPC          │
//! │  (trait implemented by TrustedPeerRegistry)                     │
//! └─────────────────────────────────────────────────────────────────┘
//! ```
//!
//! # Security Model
//!
//! The `TrustedPeerRegistry` is the **sole authority** for cluster membership.
//! A node can only participate in RAFT consensus if attested and in the registry.
//!
//! Peers are added to the registry only after:
//! 1. TDX quote verification (Intel DCAP signature chain)
//! 2. Nonce binding verification (replay attack prevention)
//! 3. Measurement whitelist check (registry lookup)

pub mod attestation;
pub mod gossip;
pub mod guardian_node_api;
pub mod trusted_peers;

// Re-exports for convenience
pub use attestation::PeerAttestationManager;
pub use gossip::{GossipConfig, GossipedPeerCache, PeerAdvertisement, PeerGossipManager};
pub use guardian_node_api::{
    create_guardian_node_router, start_guardian_node_api, GuardianNodeApiState,
    WAKE_UP_CHANNEL_CAPACITY,
};
pub use trusted_peers::TrustedPeerRegistry;

// Re-export commonly used types from peer_registry
pub use peer_registry::types::{ip_to_node_id, node_id_to_ip, BootstrapNode, NodeId};
pub use peer_registry::{IPBlacklist, MeasurementRegistryClient, VerificationError};
