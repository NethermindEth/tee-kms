//! HTTP request handlers for the attestation service

use axum::{extract::State, Json};
use base64::{engine::general_purpose::STANDARD, Engine};
use std::sync::Arc;
use tracing::{info, warn};
use validator::Validate;

use crate::{
    error::{ApiError, ApiResult},
    types::*,
};
use attestation::{TdxAttester, AttestationError};
use verification::{TdxVerifier, VerificationPolicy};

/// Application state shared across handlers
#[derive(Clone)]
pub struct AppState {
    pub attester: Arc<TdxAttester>,
    pub verifier: Arc<TdxVerifier>,
}

impl AppState {
    pub async fn new() -> ApiResult<Self> {
        // Initialize TDX attester
        let attester = TdxAttester::new()
            .map_err(|e| ApiError::Internal(format!("Failed to initialize attester: {}", e)))?;

        // Initialize TDX verifier with default policy
        let policy = VerificationPolicy::default();
        let verifier = TdxVerifier::new(policy)
            .await
            .map_err(|e| ApiError::Internal(format!("Failed to initialize verifier: {}", e)))?;

        Ok(Self {
            attester: Arc::new(attester),
            verifier: Arc::new(verifier),
        })
    }
}

/// Health check endpoint
pub async fn health_handler() -> ApiResult<Json<HealthResponse>> {
    info!("Health check requested");
    
    Ok(Json(HealthResponse {
        status: "healthy".to_string(),
        timestamp: chrono::Utc::now(),
        version: env!("CARGO_PKG_VERSION").to_string(),
    }))
}

/// Service information endpoint
pub async fn info_handler() -> ApiResult<Json<ServiceInfoResponse>> {
    info!("Service info requested");
    
    Ok(Json(ServiceInfoResponse::default()))
}

/// Generate attestation endpoint
pub async fn generate_attestation_handler(
    State(state): State<AppState>,
    Json(request): Json<AttestationRequest>,
) -> ApiResult<Json<AttestationResponse>> {
    info!("Attestation generation requested");
    
    // Validate request
    request.validate()
        .map_err(|e| ApiError::InvalidRequest(format!("Validation failed: {}", e)))?;

    // Prepare report data
    let mut report_data = [0u8; 64];
    
    // Include nonce if provided
    if let Some(nonce_b64) = &request.nonce {
        let nonce_bytes = STANDARD.decode(nonce_b64)
            .map_err(|_| ApiError::InvalidRequest("Invalid base64 nonce".to_string()))?;
        
        if nonce_bytes.len() > 32 {
            return Err(ApiError::InvalidRequest("Nonce too large (max 32 bytes)".to_string()));
        }
        
        report_data[..nonce_bytes.len()].copy_from_slice(&nonce_bytes);
    }
    
    // Include user data if provided
    if let Some(user_data_b64) = &request.user_data {
        let user_data_bytes = STANDARD.decode(user_data_b64)
            .map_err(|_| ApiError::InvalidRequest("Invalid base64 user_data".to_string()))?;
        
        if user_data_bytes.len() > 32 {
            return Err(ApiError::InvalidRequest("User data too large (max 32 bytes)".to_string()));
        }
        
        // Place user data in second half of report_data
        let start_offset = 32;
        let end_offset = start_offset + user_data_bytes.len();
        report_data[start_offset..end_offset].copy_from_slice(&user_data_bytes);
    }

    // Generate attestation
    let attestation = state.attester.attest(&report_data)
        .map_err(|e| {
            warn!("Attestation generation failed: {}", e);
            match e {
                AttestationError::TdxNotAvailable => {
                    ApiError::ServiceUnavailable
                }
                _ => ApiError::AttestationFailed(e.to_string())
            }
        })?;

    info!("Attestation generated successfully");

    // Convert to API response format
    let response = AttestationResponse {
        quote: STANDARD.encode(&attestation.quote),
        rtmr_state: RtmrStateResponse {
            rtmr0: hex::encode(&attestation.rtmr_state.rtmr0),
            rtmr1: hex::encode(&attestation.rtmr_state.rtmr1),
            rtmr2: hex::encode(&attestation.rtmr_state.rtmr2),
            rtmr3: hex::encode(&attestation.rtmr_state.rtmr3),
        },
        report_data: hex::encode(&attestation.report_data),
        timestamp: attestation.timestamp,
        version: "1.0".to_string(),
    };

    Ok(Json(response))
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{
        http::StatusCode,
        Router,
    };
    use axum_test::TestServer;
    use base64::{engine::general_purpose::STANDARD, Engine};
    use serde_json::json;

    async fn create_test_app() -> Result<Router, ApiError> {
        let state = AppState::new().await?;
        Ok(crate::api::create_router(state))
    }

    async fn create_test_app_or_skip() -> Router {
        match create_test_app().await {
            Ok(app) => app,
            Err(_) if !test_utils::TdxTestUtils::is_tdx_available() => {
                eprintln!("SKIPPED: create_test_app - TDX hardware not available");
                eprintln!("  Reason: {}", test_utils::TdxTestUtils::tdx_unavailable_reason());
                std::process::exit(0);
            }
            Err(e) => panic!("Failed to create test app: {}", e),
        }
    }

    #[tokio::test]
    async fn test_health_handler() {
        let app = create_test_app_or_skip().await;
        let server = TestServer::new(app).unwrap();

        let response = server.get("/health").await;
        
        assert_eq!(response.status_code(), StatusCode::OK);
        
        let body: HealthResponse = response.json();
        assert_eq!(body.status, "healthy");
        assert_eq!(body.version, env!("CARGO_PKG_VERSION"));
        assert!(!body.timestamp.to_string().is_empty());
    }

    #[tokio::test]
    async fn test_info_handler() {
        let app = create_test_app_or_skip().await;
        let server = TestServer::new(app).unwrap();

        let response = server.get("/info").await;
        
        assert_eq!(response.status_code(), StatusCode::OK);
        
        let body: ServiceInfoResponse = response.json();
        assert_eq!(body.service_name, "TEE-KMS Attestation Service");
        assert_eq!(body.version, env!("CARGO_PKG_VERSION"));
        assert!(!body.supported_tee_types.is_empty());
        assert!(body.supported_tee_types.contains(&"TDX".to_string()));
    }

    #[tokio::test]
    async fn test_generate_attestation_validation_empty_request() {
        let app = create_test_app_or_skip().await;
        let server = TestServer::new(app).unwrap();

        let request = json!({});
        let response = server
            .post("/v1/attestation/generate")
            .json(&request)
            .await;
        
        // Should succeed with empty request (no required fields) on TDX hardware
        assert_eq!(response.status_code(), StatusCode::OK);
    }

    #[tokio::test]
    async fn test_generate_attestation_validation_invalid_base64_nonce() {
        let app = create_test_app_or_skip().await;
        let server = TestServer::new(app).unwrap();

        let request = json!({
            "nonce": "invalid_base64!!!"
        });
        let response = server
            .post("/v1/attestation/generate")
            .json(&request)
            .await;
        
        assert_eq!(response.status_code(), StatusCode::BAD_REQUEST);
        
        let body: serde_json::Value = response.json();
        assert!(body["error"].as_str().unwrap().contains("Invalid base64 nonce"));
    }

    #[tokio::test]
    async fn test_generate_attestation_validation_invalid_base64_user_data() {
        let app = create_test_app_or_skip().await;
        let server = TestServer::new(app).unwrap();

        let request = json!({
            "user_data": "invalid_base64!!!"
        });
        let response = server
            .post("/v1/attestation/generate")
            .json(&request)
            .await;
        
        assert_eq!(response.status_code(), StatusCode::BAD_REQUEST);
        
        let body: serde_json::Value = response.json();
        assert!(body["error"].as_str().unwrap().contains("Invalid base64 user_data"));
    }

    #[tokio::test]
    async fn test_generate_attestation_validation_oversized_nonce() {
        let app = create_test_app_or_skip().await;
        let server = TestServer::new(app).unwrap();

        // Create 33-byte nonce (too large)
        let large_nonce = vec![0u8; 33];
        let request = json!({
            "nonce": STANDARD.encode(&large_nonce)
        });
        let response = server
            .post("/v1/attestation/generate")
            .json(&request)
            .await;
        
        assert_eq!(response.status_code(), StatusCode::BAD_REQUEST);
        
        let body: serde_json::Value = response.json();
        assert!(body["error"].as_str().unwrap().contains("Nonce too large"));
    }

    #[tokio::test]
    async fn test_generate_attestation_validation_oversized_user_data() {
        let app = create_test_app_or_skip().await;
        let server = TestServer::new(app).unwrap();

        // Create 33-byte user_data (too large)
        let large_user_data = vec![0u8; 33];
        let request = json!({
            "user_data": STANDARD.encode(&large_user_data)
        });
        let response = server
            .post("/v1/attestation/generate")
            .json(&request)
            .await;
        
        assert_eq!(response.status_code(), StatusCode::BAD_REQUEST);
        
        let body: serde_json::Value = response.json();
        assert!(body["error"].as_str().unwrap().contains("User data too large"));
    }

    #[tokio::test]
    async fn test_verify_attestation_validation_missing_quote() {
        let app = create_test_app_or_skip().await;
        let server = TestServer::new(app).unwrap();

        let request = json!({});
        let response = server
            .post("/v1/attestation/verify")
            .json(&request)
            .await;
        
        // Axum returns 422 for JSON deserialization failures (missing required fields)
        assert_eq!(response.status_code(), StatusCode::UNPROCESSABLE_ENTITY);
        
        // Verify the response has some error content (don't parse structure)
        let body_text = response.text();
        assert!(!body_text.is_empty(), "Error response should have content");
    }

    #[tokio::test]
    async fn test_verify_attestation_validation_invalid_base64_quote() {
        let app = create_test_app_or_skip().await;
        let server = TestServer::new(app).unwrap();

        let request = json!({
            "quote": "invalid_base64!!!"
        });
        let response = server
            .post("/v1/attestation/verify")
            .json(&request)
            .await;
        
        assert_eq!(response.status_code(), StatusCode::BAD_REQUEST);
        
        let body: serde_json::Value = response.json();
        assert!(body["error"].as_str().unwrap().contains("Invalid base64 quote"));
    }

    #[test]
    fn test_tdx_detection_comprehensive() {
        println!("=== Attestation Service TDX Detection Test ===");
        
        let is_available = test_utils::TdxTestUtils::is_tdx_available();
        println!("TDX Available: {}", is_available);
        
        if !is_available {
            println!("Reason: {}", test_utils::TdxTestUtils::tdx_unavailable_reason());
            println!("Attestation service tests will be skipped on this system.");
        } else {
            println!("TDX hardware detected! Attestation service can run full tests.");
        }
        
        println!("=== End Attestation Service TDX Detection Test ===");
        
        // This test always passes - it's just for reporting
        assert!(true);
    }

    #[test]
    fn test_report_data_construction_empty() {
        let report_data = [0u8; 64];
        
        // Test empty construction
        assert_eq!(report_data, [0u8; 64]);
    }

    #[test]
    fn test_report_data_construction_with_nonce() {
        let mut report_data = [0u8; 64];
        let nonce = b"test_nonce";
        
        // Simulate nonce placement
        report_data[..nonce.len()].copy_from_slice(nonce);
        
        assert_eq!(&report_data[..nonce.len()], nonce);
        assert_eq!(&report_data[nonce.len()..32], &vec![0u8; 32 - nonce.len()][..]);
    }

    #[test]
    fn test_report_data_construction_with_user_data() {
        let mut report_data = [0u8; 64];
        let user_data = b"test_user_data";
        
        // Simulate user_data placement in second half
        let start_offset = 32;
        let end_offset = start_offset + user_data.len();
        report_data[start_offset..end_offset].copy_from_slice(user_data);
        
        assert_eq!(&report_data[start_offset..end_offset], user_data);
        assert_eq!(&report_data[..32], &[0u8; 32]);
    }

    #[test]
    fn test_report_data_construction_with_both() {
        let mut report_data = [0u8; 64];
        let nonce = b"nonce";
        let user_data = b"user_data";
        
        // Place nonce in first half
        report_data[..nonce.len()].copy_from_slice(nonce);
        
        // Place user_data in second half
        let start_offset = 32;
        let end_offset = start_offset + user_data.len();
        report_data[start_offset..end_offset].copy_from_slice(user_data);
        
        assert_eq!(&report_data[..nonce.len()], nonce);
        assert_eq!(&report_data[start_offset..end_offset], user_data);
    }
}
/// Verify attestation endpoint
pub async fn verify_attestation_handler(
    State(state): State<AppState>,
    Json(request): Json<VerificationRequest>,
) -> ApiResult<Json<VerificationResponse>> {
    info!("Attestation verification requested");
    
    // Validate request
    request.validate()
        .map_err(|e| ApiError::InvalidRequest(format!("Validation failed: {}", e)))?;

    // Decode quote
    let quote_bytes = STANDARD.decode(&request.quote)
        .map_err(|_| ApiError::InvalidRequest("Invalid base64 quote".to_string()))?;

    // Create attestation object for verification
    let attestation = attestation::TdxAttestation {
        quote: quote_bytes,
        rtmr_state: attestation::RtmrState::new([0; 48], [0; 48], [0; 48], [0; 48]), // Will be extracted from quote
        report_data: [0; 64], // Will be extracted from quote
        timestamp: chrono::Utc::now().timestamp() as u64,
    };

    // Perform verification
    let result = state.verifier.verify(&attestation)
        .await
        .map_err(|e| {
            warn!("Verification failed: {}", e);
            ApiError::VerificationFailed(e.to_string())
        })?;

    info!("Verification completed: verified={}", result.verified);

    // Convert to API response format
    let response = VerificationResponse {
        verified: result.verified,
        tcb_status: result.tcb_status,
        quote_verification_result: result.quote_verification_result,
        collateral_expiration_status: result.collateral_expiration_status,
        advisory_ids: result.advisory_ids,
        measurements: std::collections::HashMap::new(), // TODO: Extract from verification result
        verified_at: result.verified_at,
        error: result.error,
    };

    Ok(Json(response))
}