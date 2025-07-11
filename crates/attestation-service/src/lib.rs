//! Secure TDX Attestation API Service
//!
//! This service provides a minimal, secure REST API for TDX attestation operations.
//! It follows security best practices with minimal attack surface area.

pub mod api;
pub mod error;
pub mod handlers;
pub mod middleware;
pub mod server;
pub mod types;



pub use error::{ApiError, ApiResult};
pub use server::AttestationServer;
pub use types::*;