//! Common utilities and configuration for TEE Guardian
//!
//! This crate contains shared configuration, logging, and metrics infrastructure.

#![warn(missing_docs)]
// Allow unsafe code only in the sensitive module for zeroization
#![allow(unsafe_code)]

pub mod config;
pub mod logging;
#[cfg(feature = "loki")]
pub mod loki;
pub mod metrics;
pub mod sensitive;

// Re-export constants for convenience
pub use config::*;
