//! TDX attestation verification service for validating Intel TDX trust attestations.
//!
//! This service provides comprehensive verification of TDX attestations including:
//! - Local DCAP quote verification using Intel's verification libraries
//! - Quote parsing and validation based on trustee implementation
//! - Runtime measurement verification
//! - Signature verification

pub mod dcap;
pub mod quote;
pub mod verifier;
pub mod types;
pub mod error;

pub use verifier::TdxVerifier;
pub use types::*;
pub use error::VerificationError;
pub use quote::parse_tdx_quote;