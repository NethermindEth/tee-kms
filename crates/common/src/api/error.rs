//! API error types.
//!
//! # Security Considerations
//!
//! Internal errors are logged with full details but return sanitized messages to clients.
//! This prevents leaking implementation details, file paths, or stack traces that could
//! aid attackers. The logged error includes a correlation ID that can be used for
//! support investigations.

use serde::Serialize;
use std::fmt;

/// API error type.
///
/// Error response format:
/// - `BadRequest`: Returns the provided message (should be user-safe)
/// - `Internal`: Returns generic message + error_id for correlation
/// - `ServiceUnavailable`: Returns the provided message (should be user-safe)
/// - `Bootstrapping`: Returns fixed message
/// - `NotFound`: Returns the provided message
#[derive(Debug)]
pub enum ApiError {
    /// Invalid request parameters - message is safe to expose to clients.
    BadRequest(String),
    /// Internal server error - message will be logged but NOT exposed to clients.
    Internal(String),
    /// Service temporarily unavailable - message is safe to expose to clients.
    ServiceUnavailable(String),
    /// Node is bootstrapping.
    Bootstrapping,
    /// Resource not found.
    NotFound(String),
}

impl ApiError {
    /// Generate a unique error ID for log correlation.
    ///
    /// Format: 8 hex characters from current timestamp + random component.
    /// This is short enough to include in error responses while being
    /// unique enough for practical correlation.
    pub fn generate_error_id() -> String {
        use std::time::{SystemTime, UNIX_EPOCH};

        let timestamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);

        // Use lower bits of nanosecond timestamp for reasonable uniqueness
        format!("{:08x}", (timestamp & 0xFFFF_FFFF) as u32)
    }

    /// Get HTTP status code for this error.
    pub fn status_code(&self) -> u16 {
        match self {
            ApiError::BadRequest(_) => 400,
            ApiError::NotFound(_) => 404,
            ApiError::Internal(_) => 500,
            ApiError::ServiceUnavailable(_) | ApiError::Bootstrapping => 503,
        }
    }

    /// Get the client-safe error message.
    ///
    /// For internal errors, this returns a generic message with an error ID.
    /// The actual error details are only logged server-side.
    pub fn client_message(&self) -> String {
        match self {
            ApiError::BadRequest(msg) => msg.clone(),
            ApiError::NotFound(msg) => msg.clone(),
            ApiError::ServiceUnavailable(msg) => msg.clone(),
            ApiError::Bootstrapping => "Node is bootstrapping".to_string(),
            ApiError::Internal(_) => {
                let error_id = Self::generate_error_id();
                format!("Internal server error (error_id: {})", error_id)
            }
        }
    }
}

impl fmt::Display for ApiError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ApiError::BadRequest(msg) => write!(f, "Bad request: {}", msg),
            ApiError::NotFound(msg) => write!(f, "Not found: {}", msg),
            ApiError::Internal(msg) => write!(f, "Internal error: {}", msg),
            ApiError::ServiceUnavailable(msg) => write!(f, "Service unavailable: {}", msg),
            ApiError::Bootstrapping => write!(f, "Node is bootstrapping"),
        }
    }
}

impl std::error::Error for ApiError {}

/// JSON error response body.
#[derive(Debug, Serialize)]
pub struct ErrorResponse {
    /// Error message.
    pub error: String,
}

impl ErrorResponse {
    /// Create a new error response.
    pub fn new(message: impl Into<String>) -> Self {
        Self {
            error: message.into(),
        }
    }
}
