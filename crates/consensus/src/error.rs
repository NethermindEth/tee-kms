//! Error types for consensus module

use thiserror::Error;

/// Result type for consensus operations
pub type ConsensusResult<T> = Result<T, ConsensusError>;

/// Consensus error types
#[derive(Debug, Error)]
pub enum ConsensusError {
    /// Storage error
    #[error("Storage error: {0}")]
    Storage(String),

    /// Network error
    #[error("Network error: {0}")]
    Network(String),

    /// Attestation verification failed
    #[error("Attestation verification failed: {0}")]
    AttestationFailed(String),

    /// Measurement not trusted
    #[error("Measurement not in whitelist: {0}")]
    MeasurementNotTrusted(String),

    /// Invalid join request
    #[error("Invalid join request: {0}")]
    InvalidJoinRequest(String),

    /// Node not found
    #[error("Node not found: {0}")]
    NodeNotFound(String),

    /// Serialization error
    #[error("Serialization error: {0}")]
    Serialization(#[from] bincode::Error),

    /// Attestation error
    #[error("Attestation error: {0}")]
    Attestation(#[from] attestation::Error),

    /// Configuration error
    #[error("Configuration error: {0}")]
    Config(String),

    /// Generic error
    #[error("{0}")]
    Other(String),
}
