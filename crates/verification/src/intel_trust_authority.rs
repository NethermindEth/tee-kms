use anyhow::{anyhow, Result};
use base64::{engine::general_purpose::STANDARD, Engine};
use reqwest::header::{ACCEPT, CONTENT_TYPE, USER_AGENT};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::HashMap;
use std::time::Duration;
use tracing::{debug, info, warn};

use crate::{quote_parser::ParsedTdxQuote, VerificationClaims};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ItaConfig {
    pub base_url: String,
    pub api_key: String,
    pub policy_ids: Vec<String>,
    pub allow_unmatched_policy: bool,
    pub timeout_seconds: u64,
}

#[derive(Serialize, Debug)]
struct AttestationRequest {
    quote: String,
    runtime_data: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    user_data: Option<String>,
    policy_ids: Vec<String>,
    policy_must_match: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    event_log: Option<String>,
}

#[derive(Deserialize, Debug)]
struct AttestationResponse {
    token: String,
}

#[derive(Deserialize, Debug)]
struct ErrorResponse {
    error: String,
}

pub struct IntelTrustAuthorityVerifier {
    config: ItaConfig,
    client: reqwest::Client,
}

impl IntelTrustAuthorityVerifier {
    pub async fn new(config: ItaConfig) -> Result<Self> {
        let client = reqwest::Client::builder()
            .timeout(Duration::from_secs(config.timeout_seconds))
            .build()
            .map_err(|e| anyhow!("Failed to create HTTP client: {}", e))?;

        info!("Intel Trust Authority verifier initialized");
        
        Ok(Self { config, client })
    }

    pub async fn verify_quote(
        &self,
        quote_bytes: &[u8],
        parsed_quote: &ParsedTdxQuote,
    ) -> Result<VerificationClaims> {
        info!("Starting Intel Trust Authority verification");

        let attestation_url = format!("{}/appraisal/v1/attest", self.config.base_url);
        
        // Prepare request data
        let quote_b64 = STANDARD.encode(quote_bytes);
        let runtime_data_b64 = STANDARD.encode(&parsed_quote.report_data);

        let policy_must_match = match self.config.policy_ids.is_empty() {
            true => false,
            false => !self.config.allow_unmatched_policy,
        };

        let request_data = AttestationRequest {
            quote: quote_b64,
            runtime_data: runtime_data_b64,
            user_data: None,
            policy_ids: self.config.policy_ids.clone(),
            policy_must_match,
            event_log: None,
        };

        let request_body = serde_json::to_string(&request_data)
            .map_err(|e| anyhow!("Failed to serialize request: {}", e))?;

        debug!("Sending attestation request to ITA");
        debug!("Request URL: {}", attestation_url);

        // Send request to Intel Trust Authority
        let response = self
            .client
            .post(&attestation_url)
            .header(USER_AGENT, "tee-kms-verification/0.1.0")
            .header(CONTENT_TYPE, "application/json")
            .header(ACCEPT, "application/json")
            .header("x-api-key", &self.config.api_key)
            .body(request_body)
            .send()
            .await
            .map_err(|e| anyhow!("Failed to send attestation request: {}", e))?;

        let status = response.status();
        if !status.is_success() {
            let error_body = response
                .json::<ErrorResponse>()
                .await
                .map_err(|e| anyhow!("Failed to parse error response: {}", e))?;

            return Err(anyhow!(
                "Attestation request failed: status={}, error={}",
                status,
                error_body.error
            ));
        }

        let response_data = response
            .json::<AttestationResponse>()
            .await
            .map_err(|e| anyhow!("Failed to parse attestation response: {}", e))?;

        info!("Intel Trust Authority verification completed successfully");

        // Parse the JWT token to extract claims
        let claims = self.parse_jwt_claims(&response_data.token)?;
        
        // Extract measurements from parsed quote
        let measurements = self.extract_measurements(parsed_quote);

        Ok(VerificationClaims {
            tcb_status: claims.get("tcb_status")
                .and_then(|v| v.as_str())
                .unwrap_or("Unknown")
                .to_string(),
            quote_verification_result: "ITA_VERIFIED".to_string(),
            collateral_expiration_status: claims.get("collateral_expiration_status")
                .and_then(|v| v.as_str())
                .unwrap_or("0")
                .to_string(),
            advisory_ids: claims.get("advisory_ids")
                .and_then(|v| v.as_array())
                .map(|arr| arr.iter().filter_map(|v| v.as_str().map(String::from)).collect())
                .unwrap_or_default(),
            measurements,
            timestamp: chrono::Utc::now().timestamp() as u64,
            verified_at: chrono::Utc::now(),
        })
    }

    fn parse_jwt_claims(&self, token: &str) -> Result<serde_json::Value> {
        // Simple JWT parsing - in production, you should verify the signature
        let parts: Vec<&str> = token.split('.').collect();
        if parts.len() != 3 {
            return Err(anyhow!("Invalid JWT format"));
        }

        // Decode the payload (second part)
        let payload_b64 = parts[1];
        
        // Add padding if necessary
        let padding_needed = 4 - (payload_b64.len() % 4);
        let padded_payload = if padding_needed != 4 {
            format!("{}{}", payload_b64, "=".repeat(padding_needed))
        } else {
            payload_b64.to_string()
        };

        let payload_bytes = STANDARD
            .decode(padded_payload)
            .map_err(|e| anyhow!("Failed to decode JWT payload: {}", e))?;

        let claims: serde_json::Value = serde_json::from_slice(&payload_bytes)
            .map_err(|e| anyhow!("Failed to parse JWT claims: {}", e))?;

        Ok(claims)
    }

    fn extract_measurements(&self, parsed_quote: &ParsedTdxQuote) -> HashMap<String, String> {
        let mut measurements = HashMap::new();

        measurements.insert("mr_td".to_string(), hex::encode(&parsed_quote.mr_td));
        measurements.insert("mr_config_id".to_string(), hex::encode(&parsed_quote.mr_config_id));
        measurements.insert("mr_owner".to_string(), hex::encode(&parsed_quote.mr_owner));
        measurements.insert("mr_owner_config".to_string(), hex::encode(&parsed_quote.mr_owner_config));
        
        measurements.insert("rtmr_0".to_string(), hex::encode(&parsed_quote.rtmr_0));
        measurements.insert("rtmr_1".to_string(), hex::encode(&parsed_quote.rtmr_1));
        measurements.insert("rtmr_2".to_string(), hex::encode(&parsed_quote.rtmr_2));
        measurements.insert("rtmr_3".to_string(), hex::encode(&parsed_quote.rtmr_3));

        measurements.insert("report_data".to_string(), hex::encode(&parsed_quote.report_data));

        measurements
    }
}