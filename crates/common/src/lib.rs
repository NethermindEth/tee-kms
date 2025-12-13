//! Common utilities and configuration for TEE Guardian
//!
//! This crate contains minimal shared configuration that gets measured into RTMRs.

#![forbid(unsafe_code)]
#![warn(missing_docs)]

pub mod config;

// Re-export constants for convenience
pub use config::*;
