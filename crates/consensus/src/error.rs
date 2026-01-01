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

    /// Cluster state inconsistency - transient condition during cluster formation
    ///
    /// This error occurs when there's a mismatch between discovered cluster state
    /// and our local peer information. Common causes:
    ///
    /// - **Race condition during discovery**: A peer reported a leader that hasn't
    ///   yet appeared in our measurement registry query
    /// - **Network partition healing**: Nodes have different views of cluster membership
    /// - **Stale health response**: A peer's health endpoint returned cached data
    ///   about a leader that has since been removed or changed
    ///
    /// This is typically a transient condition that resolves with retry.
    /// The coordinator will re-query the measurement registry and peers.
    #[error("Cluster state inconsistency: {message}")]
    ClusterStateInconsistency {
        /// Description of what was expected vs found
        message: String,
        /// The node ID that was expected but not found (if applicable)
        missing_node_id: Option<crate::types::NodeId>,
    },

    /// Generic error
    #[error("{0}")]
    Other(String),
}

/// Result type for peer verification operations
pub type PeerVerificationResult<T> = Result<T, PeerVerificationError>;

/// Error types for peer verification
///
/// These errors are categorized to allow different handling:
/// - Most errors: Retry with backoff (connection issues, timeouts, untrusted measurements)
/// - Malicious errors: Blacklist the peer (invalid signatures, nonce mismatch, malformed data)
#[derive(Debug, Error)]
pub enum PeerVerificationError {
    /// Connection failed - peer may not be ready yet
    #[error("Connection failed: {0}")]
    ConnectionFailed(String),

    /// Request timeout - peer may be slow or overloaded
    #[error("Request timeout: {0}")]
    Timeout(String),

    /// HTTP error from peer
    #[error("HTTP error {status}: {message}")]
    HttpError { status: u16, message: String },

    /// Failed to parse response
    #[error("Parse error: {0}")]
    ParseError(String),

    /// TDX quote verification failed - Intel has not signed/verified the CPU certs
    #[error("Attestation failed: {0}")]
    AttestationFailed(String),

    /// Measurement not in registry - untrusted code (not malicious, just not whitelisted)
    #[error("Measurement not trusted: {0}")]
    MeasurementNotTrusted(String),

    /// Nonce binding failed - replay attack or tampering
    #[error("Nonce verification failed: {0}")]
    NonceVerificationFailed(String),

    /// Quote parsing failed - malformed attestation data
    #[error("Invalid quote format: {0}")]
    InvalidQuoteFormat(String),
}

impl PeerVerificationError {
    /// Returns true if this error indicates potentially malicious behavior
    /// that should result in blacklisting the peer.
    ///
    /// Blacklist-worthy errors:
    /// - `AttestationFailed`: Intel has not signed/verified the CPU certs (fake attestation)
    /// - `NonceVerificationFailed`: Nonce mismatch indicates replay attack or tampering
    /// - `InvalidQuoteFormat`: Malformed attestation data suggests tampering
    ///
    /// NOT blacklisted:
    /// - Connection errors (peer not ready)
    /// - Timeouts (network issues)
    /// - HTTP errors (peer issues)
    /// - Parse errors (temporary issues)
    /// - MeasurementNotTrusted (legitimate peer with outdated/different code)
    pub fn should_blacklist(&self) -> bool {
        matches!(
            self,
            PeerVerificationError::AttestationFailed(_)
                | PeerVerificationError::NonceVerificationFailed(_)
                | PeerVerificationError::InvalidQuoteFormat(_)
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_should_blacklist_attestation_failed() {
        let err = PeerVerificationError::AttestationFailed("invalid signature".to_string());
        assert!(err.should_blacklist());
    }

    #[test]
    fn test_should_blacklist_nonce_verification_failed() {
        let err = PeerVerificationError::NonceVerificationFailed("nonce mismatch".to_string());
        assert!(err.should_blacklist());
    }

    #[test]
    fn test_should_blacklist_invalid_quote_format() {
        let err = PeerVerificationError::InvalidQuoteFormat("malformed data".to_string());
        assert!(err.should_blacklist());
    }

    #[test]
    fn test_should_not_blacklist_connection_failed() {
        let err = PeerVerificationError::ConnectionFailed("connection refused".to_string());
        assert!(!err.should_blacklist());
    }

    #[test]
    fn test_should_not_blacklist_timeout() {
        let err = PeerVerificationError::Timeout("request timed out".to_string());
        assert!(!err.should_blacklist());
    }

    #[test]
    fn test_should_not_blacklist_http_error() {
        let err = PeerVerificationError::HttpError {
            status: 500,
            message: "internal server error".to_string(),
        };
        assert!(!err.should_blacklist());
    }

    #[test]
    fn test_should_not_blacklist_parse_error() {
        let err = PeerVerificationError::ParseError("invalid json".to_string());
        assert!(!err.should_blacklist());
    }

    #[test]
    fn test_should_not_blacklist_measurement_not_trusted() {
        let err = PeerVerificationError::MeasurementNotTrusted("hash not in registry".to_string());
        assert!(!err.should_blacklist());
    }
}
