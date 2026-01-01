//! Error types for peer registry operations.
//!
//! This module defines error types that categorize failures by their
//! appropriate response:
//!
//! - **Transient errors**: Retry with backoff (connection, timeout)
//! - **Blacklist errors**: Add peer to blacklist (attestation failures)
//! - **Policy errors**: Log and skip (untrusted measurement)

use thiserror::Error;

/// Result type for peer registry operations.
pub type Result<T> = std::result::Result<T, PeerRegistryError>;

/// Top-level error type for peer registry operations.
#[derive(Debug, Error)]
pub enum PeerRegistryError {
    /// Error during peer verification
    #[error("Verification error: {0}")]
    Verification(#[from] VerificationError),

    /// Error communicating with measurement registry
    #[error("Measurement registry error: {0}")]
    MeasurementRegistry(#[from] MeasurementRegistryError),

    /// Configuration error
    #[error("Configuration error: {0}")]
    Config(String),

    /// Generic error
    #[error("{0}")]
    Other(String),
}

/// Error types for peer verification operations.
///
/// These errors are categorized to allow different handling strategies:
///
/// - **Transient** (retry with backoff): Connection issues, timeouts
/// - **Blacklist** (ban the peer): Invalid attestation, nonce mismatch
/// - **Policy** (log and skip): Measurement not in whitelist
#[derive(Debug, Error)]
pub enum VerificationError {
    /// Connection failed - peer may not be ready yet.
    /// **Action**: Retry with exponential backoff.
    #[error("Connection failed: {0}")]
    ConnectionFailed(String),

    /// Request timeout - peer may be slow or overloaded.
    /// **Action**: Retry with exponential backoff.
    #[error("Request timeout: {0}")]
    Timeout(String),

    /// HTTP error from peer.
    /// **Action**: Retry with exponential backoff.
    #[error("HTTP error {status}: {message}")]
    HttpError {
        /// HTTP status code
        status: u16,
        /// Error message from response
        message: String,
    },

    /// Failed to parse response.
    /// **Action**: Retry with exponential backoff (may be transient encoding issue).
    #[error("Parse error: {0}")]
    ParseError(String),

    /// TDX quote verification failed.
    /// **Action**: BLACKLIST - possible attack or incompatible TEE.
    #[error("Attestation failed: {0}")]
    AttestationFailed(String),

    /// Measurement not in registry whitelist.
    /// **Action**: Skip - legitimate peer with different/outdated code.
    #[error("Measurement not trusted: {0}")]
    MeasurementNotTrusted(String),

    /// Nonce binding failed - replay attack or tampering.
    /// **Action**: BLACKLIST - security violation.
    #[error("Nonce verification failed: {0}")]
    NonceVerificationFailed(String),

    /// Quote parsing failed - malformed attestation data.
    /// **Action**: BLACKLIST - tampering or incompatible version.
    #[error("Invalid quote format: {0}")]
    InvalidQuoteFormat(String),
}

impl VerificationError {
    /// Returns true if this error indicates potentially malicious behavior
    /// that should result in blacklisting the peer.
    ///
    /// # Blacklist-worthy errors
    ///
    /// - `AttestationFailed`: Intel hasn't signed the quote (fake attestation)
    /// - `NonceVerificationFailed`: Nonce mismatch indicates replay attack
    /// - `InvalidQuoteFormat`: Malformed data suggests tampering
    ///
    /// # NOT blacklisted
    ///
    /// - Connection errors (peer not ready)
    /// - Timeouts (network issues)
    /// - HTTP errors (peer issues)
    /// - Parse errors (temporary issues)
    /// - `MeasurementNotTrusted` (legitimate peer with different code)
    #[must_use]
    pub fn should_blacklist(&self) -> bool {
        matches!(
            self,
            Self::AttestationFailed(_)
                | Self::NonceVerificationFailed(_)
                | Self::InvalidQuoteFormat(_)
        )
    }

    /// Returns true if this error is transient and the operation should be retried.
    #[must_use]
    pub fn is_transient(&self) -> bool {
        matches!(
            self,
            Self::ConnectionFailed(_)
                | Self::Timeout(_)
                | Self::HttpError { .. }
                | Self::ParseError(_)
        )
    }
}

/// Error types for measurement registry operations.
#[derive(Debug, Error)]
pub enum MeasurementRegistryError {
    /// Failed to connect to the registry service.
    #[error("Connection failed: {0}")]
    ConnectionFailed(String),

    /// Request timed out.
    #[error("Request timeout: {0}")]
    Timeout(String),

    /// Registry returned an error response.
    #[error("Registry error (status {status}): {message}")]
    RegistryError {
        /// HTTP status code
        status: u16,
        /// Error message
        message: String,
    },

    /// Failed to parse registry response.
    #[error("Parse error: {0}")]
    ParseError(String),

    /// Invalid URL configuration.
    #[error("Invalid URL: {0}")]
    InvalidUrl(String),
}

/// Classify HTTP client errors for retry/blacklist decisions.
pub fn classify_reqwest_error(e: &reqwest::Error) -> VerificationError {
    if e.is_connect() {
        VerificationError::ConnectionFailed(e.to_string())
    } else if e.is_timeout() {
        VerificationError::Timeout(e.to_string())
    } else if e.is_request() {
        VerificationError::ConnectionFailed(format!("Request error: {e}"))
    } else {
        VerificationError::ParseError(e.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_should_blacklist_attestation_failed() {
        let err = VerificationError::AttestationFailed("invalid".to_string());
        assert!(err.should_blacklist());
    }

    #[test]
    fn test_should_blacklist_nonce_failed() {
        let err = VerificationError::NonceVerificationFailed("mismatch".to_string());
        assert!(err.should_blacklist());
    }

    #[test]
    fn test_should_blacklist_invalid_quote() {
        let err = VerificationError::InvalidQuoteFormat("malformed".to_string());
        assert!(err.should_blacklist());
    }

    #[test]
    fn test_should_not_blacklist_connection() {
        let err = VerificationError::ConnectionFailed("refused".to_string());
        assert!(!err.should_blacklist());
    }

    #[test]
    fn test_should_not_blacklist_timeout() {
        let err = VerificationError::Timeout("timed out".to_string());
        assert!(!err.should_blacklist());
    }

    #[test]
    fn test_should_not_blacklist_measurement() {
        let err = VerificationError::MeasurementNotTrusted("not in registry".to_string());
        assert!(!err.should_blacklist());
    }

    #[test]
    fn test_is_transient_connection() {
        let err = VerificationError::ConnectionFailed("refused".to_string());
        assert!(err.is_transient());
    }

    #[test]
    fn test_is_transient_timeout() {
        let err = VerificationError::Timeout("timed out".to_string());
        assert!(err.is_transient());
    }

    #[test]
    fn test_is_not_transient_attestation() {
        let err = VerificationError::AttestationFailed("failed".to_string());
        assert!(!err.is_transient());
    }
}
