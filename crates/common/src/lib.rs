//! Common utilities and configuration for TEE Guardian
//!
//! This crate contains shared configuration, logging, and metrics infrastructure.

#![warn(missing_docs)]
// Allow unsafe code only in the sensitive module for zeroization
#![allow(unsafe_code)]

pub mod bytes;
pub mod config;
pub mod logging;
pub mod metrics;
pub mod sensitive;

// Re-export for convenience
pub use bytes::{Bytes32, Bytes48};
pub use config::*;
