//! Error types for the attestation service

use axum::{
    http::StatusCode,
    response::{IntoResponse, Response},
    Json,
};
use serde_json::json;
use thiserror::Error;

pub type ApiResult<T> = Result<T, ApiError>;

#[derive(Error, Debug)]
pub enum ApiError {
    #[error("Invalid request: {0}")]
    InvalidRequest(String),

    #[error("Attestation generation failed: {0}")]
    AttestationFailed(String),

    #[error("Verification failed: {0}")]
    VerificationFailed(String),

    #[error("Rate limit exceeded")]
    RateLimitExceeded,

    #[error("Request timeout")]
    Timeout,

    #[error("Internal server error: {0}")]
    Internal(String),

    #[error("Service unavailable")]
    ServiceUnavailable,
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let (status, error_message) = match self {
            ApiError::InvalidRequest(msg) => (StatusCode::BAD_REQUEST, msg),
            ApiError::AttestationFailed(msg) => (StatusCode::UNPROCESSABLE_ENTITY, msg),
            ApiError::VerificationFailed(msg) => (StatusCode::UNPROCESSABLE_ENTITY, msg),
            ApiError::RateLimitExceeded => (
                StatusCode::TOO_MANY_REQUESTS,
                "Rate limit exceeded".to_string(),
            ),
            ApiError::Timeout => (StatusCode::REQUEST_TIMEOUT, "Request timeout".to_string()),
            ApiError::Internal(msg) => (StatusCode::INTERNAL_SERVER_ERROR, msg),
            ApiError::ServiceUnavailable => (
                StatusCode::SERVICE_UNAVAILABLE,
                "Service unavailable".to_string(),
            ),
        };

        let body = Json(json!({
            "error": error_message,
            "timestamp": chrono::Utc::now().to_rfc3339(),
        }));

        (status, body).into_response()
    }
}

impl From<attestation::AttestationError> for ApiError {
    fn from(err: attestation::AttestationError) -> Self {
        ApiError::AttestationFailed(err.to_string())
    }
}

impl From<verification::VerificationError> for ApiError {
    fn from(err: verification::VerificationError) -> Self {
        ApiError::VerificationFailed(err.to_string())
    }
}

impl From<anyhow::Error> for ApiError {
    fn from(err: anyhow::Error) -> Self {
        ApiError::Internal(err.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::response::IntoResponse;
    use serde_json::Value;

    #[test]
    fn test_api_error_display() {
        let error = ApiError::InvalidRequest("test message".to_string());
        assert_eq!(error.to_string(), "Invalid request: test message");

        let error = ApiError::AttestationFailed("attestation error".to_string());
        assert_eq!(error.to_string(), "Attestation generation failed: attestation error");

        let error = ApiError::VerificationFailed("verification error".to_string());
        assert_eq!(error.to_string(), "Verification failed: verification error");

        let error = ApiError::RateLimitExceeded;
        assert_eq!(error.to_string(), "Rate limit exceeded");

        let error = ApiError::Timeout;
        assert_eq!(error.to_string(), "Request timeout");

        let error = ApiError::Internal("internal error".to_string());
        assert_eq!(error.to_string(), "Internal server error: internal error");

        let error = ApiError::ServiceUnavailable;
        assert_eq!(error.to_string(), "Service unavailable");
    }

    #[tokio::test]
    async fn test_api_error_into_response() {
        let error = ApiError::InvalidRequest("test validation error".to_string());
        let response = error.into_response();
        
        assert_eq!(response.status(), StatusCode::BAD_REQUEST);
        
        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let json: Value = serde_json::from_slice(&body).unwrap();
        
        assert_eq!(json["error"], "test validation error");
        assert!(json["timestamp"].is_string());
    }

    #[tokio::test]
    async fn test_attestation_failed_response() {
        let error = ApiError::AttestationFailed("TDX not available".to_string());
        let response = error.into_response();
        
        assert_eq!(response.status(), StatusCode::UNPROCESSABLE_ENTITY);
        
        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let json: Value = serde_json::from_slice(&body).unwrap();
        
        assert_eq!(json["error"], "TDX not available");
    }

    #[tokio::test]
    async fn test_verification_failed_response() {
        let error = ApiError::VerificationFailed("Invalid quote".to_string());
        let response = error.into_response();
        
        assert_eq!(response.status(), StatusCode::UNPROCESSABLE_ENTITY);
        
        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let json: Value = serde_json::from_slice(&body).unwrap();
        
        assert_eq!(json["error"], "Invalid quote");
    }

    #[tokio::test]
    async fn test_rate_limit_exceeded_response() {
        let error = ApiError::RateLimitExceeded;
        let response = error.into_response();
        
        assert_eq!(response.status(), StatusCode::TOO_MANY_REQUESTS);
        
        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let json: Value = serde_json::from_slice(&body).unwrap();
        
        assert_eq!(json["error"], "Rate limit exceeded");
    }

    #[tokio::test]
    async fn test_timeout_response() {
        let error = ApiError::Timeout;
        let response = error.into_response();
        
        assert_eq!(response.status(), StatusCode::REQUEST_TIMEOUT);
        
        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let json: Value = serde_json::from_slice(&body).unwrap();
        
        assert_eq!(json["error"], "Request timeout");
    }

    #[tokio::test]
    async fn test_internal_error_response() {
        let error = ApiError::Internal("Database connection failed".to_string());
        let response = error.into_response();
        
        assert_eq!(response.status(), StatusCode::INTERNAL_SERVER_ERROR);
        
        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let json: Value = serde_json::from_slice(&body).unwrap();
        
        assert_eq!(json["error"], "Database connection failed");
    }

    #[tokio::test]
    async fn test_service_unavailable_response() {
        let error = ApiError::ServiceUnavailable;
        let response = error.into_response();
        
        assert_eq!(response.status(), StatusCode::SERVICE_UNAVAILABLE);
        
        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let json: Value = serde_json::from_slice(&body).unwrap();
        
        assert_eq!(json["error"], "Service unavailable");
    }

    #[test]
    fn test_from_attestation_error() {
        let attestation_error = attestation::AttestationError::TdxNotAvailable;
        let api_error: ApiError = attestation_error.into();
        
        match api_error {
            ApiError::AttestationFailed(msg) => {
                assert!(msg.contains("TDX device not available"));
            }
            _ => panic!("Expected AttestationFailed variant"),
        }
    }

    #[test]
    fn test_from_verification_error() {
        let verification_error = verification::VerificationError::QuoteParsingFailed("Bad quote".to_string());
        let api_error: ApiError = verification_error.into();
        
        match api_error {
            ApiError::VerificationFailed(msg) => {
                assert!(msg.contains("Bad quote"));
            }
            _ => panic!("Expected VerificationFailed variant"),
        }
    }

    #[test]
    fn test_from_anyhow_error() {
        let anyhow_error = anyhow::anyhow!("Something went wrong");
        let api_error: ApiError = anyhow_error.into();
        
        match api_error {
            ApiError::Internal(msg) => {
                assert_eq!(msg, "Something went wrong");
            }
            _ => panic!("Expected Internal variant"),
        }
    }

    #[tokio::test]
    async fn test_error_response_timestamp_format() {
        let error = ApiError::InvalidRequest("test".to_string());
        let response = error.into_response();
        
        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let json: Value = serde_json::from_slice(&body).unwrap();
        
        let timestamp = json["timestamp"].as_str().unwrap();
        // Verify it's a valid RFC3339 timestamp
        assert!(chrono::DateTime::parse_from_rfc3339(timestamp).is_ok());
    }

    #[test]
    fn test_api_result_type() {
        let success: ApiResult<String> = Ok("success".to_string());
        assert!(success.is_ok());
        
        let failure: ApiResult<String> = Err(ApiError::InvalidRequest("error".to_string()));
        assert!(failure.is_err());
    }
}