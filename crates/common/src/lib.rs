//! Common utilities and configuration for TEE Guardian
//!
//! This crate contains shared configuration, logging, metrics, and API types.

#![warn(missing_docs)]
// Allow unsafe code only in the sensitive module for zeroization
#![allow(unsafe_code)]

pub mod api;
pub mod bytes;
pub mod config;
pub mod http;
pub mod logging;
pub mod metrics;
pub mod sensitive;

// Re-export for convenience
pub use api::{ApiError, ErrorResponse, HealthResponse, MIN_PEERS_FOR_BOOTSTRAP};
pub use bytes::{Bytes32, Bytes48};
pub use config::*;
pub use http::{create_client, create_client_with_connect_timeout};
