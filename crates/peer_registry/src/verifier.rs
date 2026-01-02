//! Peer attestation verification.
//!
//! This module provides the core attestation verification logic for TDX peers.
//! It implements a challenge-response protocol with nonce binding to prevent
//! replay attacks.
//!
//! # Protocol Flow
//!
//! ```text
//! Verifier (us)                         Candidate (peer)
//!     |                                      |
//!     |-- GET /guardian_node/attestation/{nonce} --->|
//!     |                                      | Generate TDX quote
//!     |                                      | with nonce in report_data
//!     |<--- AttestationResponse ------------|
//!     |                                      |
//!     | 1. Verify DCAP signature             |
//!     | 2. Check nonce binding               |
//!     | 3. Query measurement registry        |
//!     | 4. Return result                     |
//! ```
//!
//! # Security Properties
//!
//! - **Freshness**: Random nonce prevents replay of old attestations
//! - **Binding**: Nonce in `report_data` is cryptographically bound to quote
//! - **Integrity**: Intel DCAP signature proves quote came from genuine TDX CPU
//! - **Authorization**: Measurement registry whitelist controls allowed code

use crate::error::{classify_reqwest_error, VerificationError};
use crate::measurement::MeasurementRegistryClient;
use crate::types::NodeId;
use base64::Engine;
use sha2::{Digest, Sha256};
use std::net::Ipv4Addr;
use std::time::Duration;
use tracing::{debug, info};

/// Attestation response from a peer.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct AttestationResponse {
    /// Base64-encoded TDX quote
    pub quote: String,
    /// RTMR measurements
    pub rtmr_state: RtmrStateResponse,
    /// Report data (hex-encoded, contains our nonce)
    pub report_data: String,
    /// Unix timestamp when attestation was generated
    pub timestamp: u64,
}

/// RTMR state from attestation response.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct RtmrStateResponse {
    /// RTMR register 0 (hex-encoded)
    pub rtmr0: String,
    /// RTMR register 1 (hex-encoded)
    pub rtmr1: String,
    /// RTMR register 2 (hex-encoded)
    pub rtmr2: String,
    /// RTMR register 3 (hex-encoded)
    pub rtmr3: String,
}

/// Result of successful attestation verification.
///
/// Note: This struct does not implement `Clone` because `Quote` contains
/// large binary data structures that shouldn't be cloned unnecessarily.
/// Extract the fields you need before dropping the result.
#[derive(Debug)]
pub struct VerificationResult {
    /// SHA256 hash of concatenated RTMRs (hex-encoded)
    pub measurement_hash: String,
    /// The RTMR values from the attestation
    pub rtmr_state: attestation::RtmrState,
    /// Parsed TDX quote for observability
    pub quote: attestation::quote::Quote,
}

/// Default timeout for attestation requests.
const ATTESTATION_REQUEST_TIMEOUT: Duration = Duration::from_secs(30);

/// Default timeout for connection establishment.
const CONNECT_TIMEOUT: Duration = Duration::from_secs(10);

/// Verify a peer's TDX attestation.
///
/// This function implements the full attestation verification protocol:
///
/// 1. Generate random nonce (replay protection)
/// 2. Request attestation from peer with nonce
/// 3. Verify TDX quote signature (Intel DCAP)
/// 4. Verify nonce binding in report_data
/// 5. Compute measurement hash from RTMRs
/// 6. Verify measurement is in registry whitelist
///
/// # Arguments
///
/// * `registry_client` - Client for querying measurement registry
/// * `namespace` - Namespace to verify against (e.g., "guardian")
/// * `node_id` - Node ID of the peer being verified (for logging)
/// * `peer_ip` - IP address of the peer
/// * `api_port` - API port of the peer (typically 8443)
///
/// # Returns
///
/// * `Ok(VerificationResult)` - Attestation verified successfully
/// * `Err(VerificationError)` - Verification failed (see error type for details)
///
/// # Security
///
/// The caller should check [`VerificationError::should_blacklist`] to determine
/// if the peer should be blacklisted for security violations.
pub async fn verify_peer(
    registry_client: &MeasurementRegistryClient,
    namespace: &str,
    node_id: NodeId,
    peer_ip: &Ipv4Addr,
    api_port: u16,
) -> Result<VerificationResult, VerificationError> {
    info!(
        peer_ip = %peer_ip,
        node_id = node_id,
        "Starting peer attestation verification"
    );

    // 1. Generate random nonce (32 bytes)
    let nonce: Vec<u8> = (0..32).map(|_| rand::random::<u8>()).collect();
    let nonce_hex = hex::encode(&nonce);

    debug!(
        node_id = node_id,
        nonce_hex = %nonce_hex,
        "Generated nonce for attestation challenge"
    );

    // 2. Request attestation from peer
    let attestation_response = request_attestation(peer_ip, api_port, &nonce_hex).await?;

    debug!(node_id = node_id, "Received attestation response from peer");

    // 3. Parse and verify TDX quote
    let (attestation, rtmr_state, quote) = parse_attestation(&attestation_response)?;

    // 4. Verify TDX quote signature (Intel DCAP)
    verify_tdx_signature(&attestation, peer_ip)?;

    info!(peer_ip = %peer_ip, "TDX quote signature verified");

    // 5. Verify nonce binding (replay protection)
    verify_nonce_binding(&attestation.report_data, &nonce)?;

    debug!(node_id = node_id, "Nonce binding verified");

    // 6. Compute measurement hash from RTMRs
    let measurement_hash = compute_measurement_hash(&rtmr_state);

    debug!(
        node_id = node_id,
        measurement_hash = %measurement_hash,
        "Computed measurement hash"
    );

    // 7. Verify measurement is in registry whitelist
    let is_trusted = registry_client
        .verify_measurement(namespace, &measurement_hash)
        .await
        .map_err(|e| {
            VerificationError::ConnectionFailed(format!(
                "Failed to verify measurement with registry: {e}"
            ))
        })?;

    if !is_trusted {
        return Err(VerificationError::MeasurementNotTrusted(format!(
            "Measurement hash {measurement_hash} not in registry namespace '{namespace}'"
        )));
    }

    info!(
        peer_ip = %peer_ip,
        measurement_hash = %measurement_hash,
        "Peer attestation verified successfully"
    );

    Ok(VerificationResult {
        measurement_hash,
        rtmr_state,
        quote,
    })
}

/// Request attestation from a peer.
async fn request_attestation(
    peer_ip: &Ipv4Addr,
    api_port: u16,
    nonce_hex: &str,
) -> Result<AttestationResponse, VerificationError> {
    let url = format!("http://{peer_ip}:{api_port}/guardian_node/attestation/{nonce_hex}");

    debug!(url = %url, "Requesting attestation from peer");

    let client = reqwest::Client::builder()
        .timeout(ATTESTATION_REQUEST_TIMEOUT)
        .connect_timeout(CONNECT_TIMEOUT)
        .build()
        .map_err(|e| VerificationError::ConnectionFailed(format!("Failed to create client: {e}")))?;

    let response = client
        .get(&url)
        .send()
        .await
        .map_err(|e| classify_reqwest_error(&e))?;

    if !response.status().is_success() {
        let status = response.status().as_u16();
        let message = response.text().await.unwrap_or_default();
        return Err(VerificationError::HttpError { status, message });
    }

    response.json().await.map_err(|e| {
        VerificationError::ParseError(format!("Failed to parse attestation response: {e}"))
    })
}

/// Parse attestation response into internal structures.
fn parse_attestation(
    response: &AttestationResponse,
) -> Result<(attestation::TdxAttestation, attestation::RtmrState, attestation::quote::Quote), VerificationError> {
    // Decode base64 quote
    let quote_bytes = base64::prelude::BASE64_STANDARD
        .decode(&response.quote)
        .map_err(|e| VerificationError::InvalidQuoteFormat(format!("Failed to decode quote: {e}")))?;

    // Parse RTMRs
    let rtmr_state = attestation::RtmrState {
        rtmr0: decode_rtmr(&response.rtmr_state.rtmr0, "rtmr0")?,
        rtmr1: decode_rtmr(&response.rtmr_state.rtmr1, "rtmr1")?,
        rtmr2: decode_rtmr(&response.rtmr_state.rtmr2, "rtmr2")?,
        rtmr3: decode_rtmr(&response.rtmr_state.rtmr3, "rtmr3")?,
    };

    // Decode report_data
    let report_data: [u8; 64] = hex::decode(&response.report_data)
        .map_err(|e| {
            VerificationError::InvalidQuoteFormat(format!("Failed to decode report_data: {e}"))
        })?
        .try_into()
        .map_err(|v: Vec<u8>| {
            VerificationError::InvalidQuoteFormat(format!(
                "Invalid report_data length: {} (expected 64)",
                v.len()
            ))
        })?;

    let attestation = attestation::TdxAttestation {
        quote: quote_bytes.clone(),
        rtmr_state: rtmr_state.clone(),
        report_data,
        timestamp: response.timestamp,
    };

    // Parse quote structure for observability
    let quote = attestation::quote::parse_quote(&quote_bytes).map_err(|e| {
        VerificationError::InvalidQuoteFormat(format!("Failed to parse quote structure: {e}"))
    })?;

    Ok((attestation, rtmr_state, quote))
}

/// Decode a hex-encoded RTMR value.
fn decode_rtmr(hex_str: &str, name: &str) -> Result<[u8; 48], VerificationError> {
    hex::decode(hex_str)
        .map_err(|e| VerificationError::InvalidQuoteFormat(format!("Failed to decode {name}: {e}")))?
        .try_into()
        .map_err(|_| VerificationError::InvalidQuoteFormat(format!("Invalid {name} length")))
}

/// Verify TDX quote signature using Intel DCAP.
fn verify_tdx_signature(
    attestation: &attestation::TdxAttestation,
    peer_ip: &Ipv4Addr,
) -> Result<(), VerificationError> {
    let policy = attestation::VerificationPolicy::default();

    let result = attestation
        .verify(&policy)
        .map_err(|e| VerificationError::AttestationFailed(format!("TDX verification error: {e}")))?;

    if !result.verified {
        return Err(VerificationError::AttestationFailed(
            result
                .error
                .unwrap_or_else(|| format!("TDX verification failed for {peer_ip}")),
        ));
    }

    Ok(())
}

/// Verify that the nonce is correctly bound in report_data.
fn verify_nonce_binding(report_data: &[u8; 64], expected_nonce: &[u8]) -> Result<(), VerificationError> {
    if report_data[..expected_nonce.len()] != *expected_nonce {
        return Err(VerificationError::NonceVerificationFailed(
            "Nonce not properly bound to attestation report_data".to_string(),
        ));
    }
    Ok(())
}

/// Compute SHA256 hash of concatenated RTMRs.
fn compute_measurement_hash(rtmr_state: &attestation::RtmrState) -> String {
    let mut hasher = Sha256::new();
    hasher.update(&rtmr_state.rtmr0);
    hasher.update(&rtmr_state.rtmr1);
    hasher.update(&rtmr_state.rtmr2);
    hasher.update(&rtmr_state.rtmr3);
    hex::encode(hasher.finalize())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_compute_measurement_hash() {
        let rtmr_state = attestation::RtmrState {
            rtmr0: [1u8; 48],
            rtmr1: [2u8; 48],
            rtmr2: [3u8; 48],
            rtmr3: [4u8; 48],
        };

        let hash = compute_measurement_hash(&rtmr_state);

        // Hash should be 64 hex characters (32 bytes)
        assert_eq!(hash.len(), 64);
        // Hash should be deterministic
        assert_eq!(hash, compute_measurement_hash(&rtmr_state));
    }

    #[test]
    fn test_verify_nonce_binding_success() {
        let nonce = [0x12, 0x34, 0x56, 0x78];
        let mut report_data = [0u8; 64];
        report_data[..4].copy_from_slice(&nonce);

        assert!(verify_nonce_binding(&report_data, &nonce).is_ok());
    }

    #[test]
    fn test_verify_nonce_binding_failure() {
        let nonce = [0x12, 0x34, 0x56, 0x78];
        let report_data = [0u8; 64]; // All zeros - doesn't match

        let result = verify_nonce_binding(&report_data, &nonce);
        assert!(matches!(
            result,
            Err(VerificationError::NonceVerificationFailed(_))
        ));
    }

    #[test]
    fn test_decode_rtmr_success() {
        let hex_str = hex::encode([0xABu8; 48]);
        let result = decode_rtmr(&hex_str, "rtmr0");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), [0xABu8; 48]);
    }

    #[test]
    fn test_decode_rtmr_invalid_hex() {
        let result = decode_rtmr("not_valid_hex", "rtmr0");
        assert!(matches!(
            result,
            Err(VerificationError::InvalidQuoteFormat(_))
        ));
    }

    #[test]
    fn test_decode_rtmr_wrong_length() {
        let hex_str = hex::encode([0xABu8; 32]); // Wrong length
        let result = decode_rtmr(&hex_str, "rtmr0");
        assert!(matches!(
            result,
            Err(VerificationError::InvalidQuoteFormat(_))
        ));
    }
}
