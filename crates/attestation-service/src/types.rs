//! API request and response types with strict validation

use serde::{Deserialize, Serialize};
use validator::Validate;

/// Health check response
#[derive(Debug, Serialize, Deserialize)]
pub struct HealthResponse {
    pub status: String,
    pub timestamp: chrono::DateTime<chrono::Utc>,
    pub version: String,
}

/// Request to generate a new attestation
#[derive(Debug, Deserialize, Validate)]
pub struct AttestationRequest {
    /// Optional nonce/challenge data (base64 encoded, max 64 bytes when decoded)
    #[validate(length(max = 88))] // base64 encoding of 64 bytes = 88 chars
    pub nonce: Option<String>,
    
    /// Optional user data (base64 encoded, max 64 bytes when decoded)
    #[validate(length(max = 88))]
    pub user_data: Option<String>,
}

/// Response containing generated attestation
#[derive(Debug, Serialize)]
pub struct AttestationResponse {
    /// Base64-encoded TDX quote
    pub quote: String,
    
    /// RTMR measurements
    pub rtmr_state: RtmrStateResponse,
    
    /// Report data that was attested
    pub report_data: String,
    
    /// Timestamp when attestation was generated
    pub timestamp: u64,
    
    /// Attestation format version
    pub version: String,
}

/// RTMR state in API response
#[derive(Debug, Serialize)]
pub struct RtmrStateResponse {
    /// Boot measurement (hex encoded)
    pub rtmr0: String,
    /// Kernel measurement (hex encoded)
    pub rtmr1: String,
    /// Application measurement (hex encoded)
    pub rtmr2: String,
    /// Reserved measurement (hex encoded)
    pub rtmr3: String,
}

/// Request to verify an attestation
#[derive(Debug, Deserialize, Validate)]
pub struct VerificationRequest {
    /// Base64-encoded TDX quote to verify
    #[validate(length(min = 1, max = 10000))] // Reasonable quote size limits
    pub quote: String,
    
    /// Optional verification policy (JSON)
    pub policy: Option<serde_json::Value>,
    
    /// Expected nonce/challenge (base64 encoded)
    #[validate(length(max = 88))]
    pub expected_nonce: Option<String>,
}

/// Response containing verification results
#[derive(Debug, Serialize)]
pub struct VerificationResponse {
    /// Whether verification succeeded
    pub verified: bool,
    
    /// TCB status from verification
    pub tcb_status: String,
    
    /// Quote verification result
    pub quote_verification_result: String,
    
    /// Collateral expiration status
    pub collateral_expiration_status: String,
    
    /// Security advisory IDs
    pub advisory_ids: Vec<String>,
    
    /// Extracted measurements
    pub measurements: std::collections::HashMap<String, String>,
    
    /// Verification timestamp
    pub verified_at: chrono::DateTime<chrono::Utc>,
    
    /// Error message if verification failed
    pub error: Option<String>,
}

/// Service information response
#[derive(Debug, Serialize, Deserialize)]
pub struct ServiceInfoResponse {
    pub service_name: String,
    pub version: String,
    pub description: String,
    pub supported_tee_types: Vec<String>,
    pub api_version: String,
}

impl Default for ServiceInfoResponse {
    fn default() -> Self {
        Self {
            service_name: "TEE-KMS Attestation Service".to_string(),
            version: env!("CARGO_PKG_VERSION").to_string(),
            description: "Secure TDX attestation service for confidential computing".to_string(),
            supported_tee_types: vec!["TDX".to_string()],
            api_version: "v1".to_string(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use base64::{engine::general_purpose::STANDARD, Engine};
    use serde_json::json;
    use validator::Validate;

    #[test]
    fn test_health_response_serialization() {
        let response = HealthResponse {
            status: "healthy".to_string(),
            timestamp: chrono::Utc::now(),
            version: "1.0.0".to_string(),
        };

        let json = serde_json::to_string(&response).unwrap();
        assert!(json.contains("healthy"));
        assert!(json.contains("1.0.0"));
    }

    #[test]
    fn test_attestation_request_validation_valid() {
        let request = AttestationRequest {
            nonce: Some(STANDARD.encode(b"test_nonce")),
            user_data: Some(STANDARD.encode(b"test_data")),
        };

        assert!(request.validate().is_ok());
    }

    #[test]
    fn test_attestation_request_validation_empty() {
        let request = AttestationRequest {
            nonce: None,
            user_data: None,
        };

        assert!(request.validate().is_ok());
    }

    #[test]
    fn test_attestation_request_validation_oversized_nonce() {
        // Create base64 string longer than 88 characters
        let long_nonce = "a".repeat(100);
        let request = AttestationRequest {
            nonce: Some(long_nonce),
            user_data: None,
        };

        assert!(request.validate().is_err());
    }

    #[test]
    fn test_attestation_request_validation_oversized_user_data() {
        let long_user_data = "a".repeat(100);
        let request = AttestationRequest {
            nonce: None,
            user_data: Some(long_user_data),
        };

        assert!(request.validate().is_err());
    }

    #[test]
    fn test_attestation_request_deserialization() {
        let json = json!({
            "nonce": "dGVzdF9ub25jZQ==",
            "user_data": "dGVzdF9kYXRh"
        });

        let request: AttestationRequest = serde_json::from_value(json).unwrap();
        assert_eq!(request.nonce, Some("dGVzdF9ub25jZQ==".to_string()));
        assert_eq!(request.user_data, Some("dGVzdF9kYXRh".to_string()));
    }

    #[test]
    fn test_attestation_response_serialization() {
        let response = AttestationResponse {
            quote: STANDARD.encode(b"fake_quote"),
            rtmr_state: RtmrStateResponse {
                rtmr0: hex::encode([1u8; 48]),
                rtmr1: hex::encode([2u8; 48]),
                rtmr2: hex::encode([3u8; 48]),
                rtmr3: hex::encode([4u8; 48]),
            },
            report_data: hex::encode([0u8; 64]),
            timestamp: 1234567890,
            version: "1.0".to_string(),
        };

        let json = serde_json::to_string(&response).unwrap();
        assert!(json.contains("fake_quote"));
        assert!(json.contains("1234567890"));
    }

    #[test]
    fn test_verification_request_validation_valid() {
        let request = VerificationRequest {
            quote: STANDARD.encode(b"test_quote"),
            policy: None,
            expected_nonce: Some(STANDARD.encode(b"nonce")),
        };

        assert!(request.validate().is_ok());
    }

    #[test]
    fn test_verification_request_validation_empty_quote() {
        let request = VerificationRequest {
            quote: "".to_string(),
            policy: None,
            expected_nonce: None,
        };

        assert!(request.validate().is_err());
    }

    #[test]
    fn test_verification_request_validation_oversized_quote() {
        let large_quote = "a".repeat(15000);
        let request = VerificationRequest {
            quote: large_quote,
            policy: None,
            expected_nonce: None,
        };

        assert!(request.validate().is_err());
    }

    #[test]
    fn test_verification_request_validation_oversized_nonce() {
        let long_nonce = "a".repeat(100);
        let request = VerificationRequest {
            quote: STANDARD.encode(b"test_quote"),
            policy: None,
            expected_nonce: Some(long_nonce),
        };

        assert!(request.validate().is_err());
    }

    #[test]
    fn test_verification_request_with_policy() {
        let policy = json!({
            "min_tcb_version": "1.0",
            "trusted_measurements": ["abc123"]
        });

        let request = VerificationRequest {
            quote: STANDARD.encode(b"test_quote"),
            policy: Some(policy.clone()),
            expected_nonce: None,
        };

        assert!(request.validate().is_ok());
        assert_eq!(request.policy, Some(policy));
    }

    #[test]
    fn test_verification_response_serialization() {
        let mut measurements = std::collections::HashMap::new();
        measurements.insert("rtmr0".to_string(), hex::encode([1u8; 48]));

        let response = VerificationResponse {
            verified: true,
            tcb_status: "OK".to_string(),
            quote_verification_result: "OK".to_string(),
            collateral_expiration_status: "OK".to_string(),
            advisory_ids: vec!["INTEL-SA-00001".to_string()],
            measurements,
            verified_at: chrono::Utc::now(),
            error: None,
        };

        let json = serde_json::to_string(&response).unwrap();
        assert!(json.contains("\"verified\":true"));
        assert!(json.contains("INTEL-SA-00001"));
    }

    #[test]
    fn test_service_info_response_default() {
        let info = ServiceInfoResponse::default();
        
        assert_eq!(info.service_name, "TEE-KMS Attestation Service");
        assert_eq!(info.version, env!("CARGO_PKG_VERSION"));
        assert!(info.supported_tee_types.contains(&"TDX".to_string()));
        assert_eq!(info.api_version, "v1");
    }

    #[test]
    fn test_service_info_response_serialization() {
        let info = ServiceInfoResponse::default();
        let json = serde_json::to_string(&info).unwrap();
        
        assert!(json.contains("TEE-KMS Attestation Service"));
        assert!(json.contains("TDX"));
        assert!(json.contains("v1"));
    }

    #[test]
    fn test_rtmr_state_response_serialization() {
        let rtmr_state = RtmrStateResponse {
            rtmr0: hex::encode([0x01; 48]),
            rtmr1: hex::encode([0x02; 48]),
            rtmr2: hex::encode([0x03; 48]),
            rtmr3: hex::encode([0x04; 48]),
        };

        let json = serde_json::to_string(&rtmr_state).unwrap();
        assert!(json.contains("010101")); // Part of hex-encoded [0x01; 48]
        assert!(json.contains("020202")); // Part of hex-encoded [0x02; 48]
    }

    #[test]
    fn test_base64_encoding_limits() {
        // Test that 64 bytes encodes to exactly 88 base64 characters
        let data_64_bytes = vec![0u8; 64];
        let encoded = STANDARD.encode(&data_64_bytes);
        assert_eq!(encoded.len(), 88);

        // Test that 65 bytes would exceed our limit
        let data_65_bytes = vec![0u8; 65];
        let encoded_65 = STANDARD.encode(&data_65_bytes);
        assert!(encoded_65.len() > 88);
    }
}