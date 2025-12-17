//! Guardian - TEE-based Key Management Service
//!
//! Main service that coordinates all Guardian functionality:
//! - TDX attestation generation and verification
//! - RAFT consensus for distributed key management
//! - HTTP API for all operations

pub mod api_server;

pub use api_server::{start_api_server, ApiState};
