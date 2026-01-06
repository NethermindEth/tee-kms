//! Type definitions for TEE attestation verification.
//!
//! This module contains all data structures used in attestation:
//! - [`ParsedAttestation`] - Platform-agnostic attestation result
//! - [`TrustedMeasurement`] - Registry-sourced trusted values
//! - [`RegistrationResponse`] / [`VerificationResponse`] - API responses
//! - Node and peer types for discovery

mod attestation;
mod measurement;
mod node;
mod response;

pub use attestation::ParsedAttestation;
pub use measurement::{
    CpuModel, SnpMeasurement, SnpMinimumTcb, SnpPlatformConstraints, TdxMeasurement, TdxMinimumTcb,
    TdxPlatformConstraints, TrustedMeasurement, TrustedMeasurementData,
};
pub use node::{
    ip_to_node_id, node_id_to_ip, BlacklistReason, BootstrapNode, NodeDiscoveryResponse, NodeId,
    PeerState, RevokedReason,
};
pub use response::{RegistrationResponse, VerificationResponse};
