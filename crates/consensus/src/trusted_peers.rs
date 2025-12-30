//! Trusted peer registry - the sole authority for RAFT cluster membership.
//! Peers are added only after successful mutual TDX attestation.

use crate::error::{PeerVerificationError, PeerVerificationResult};
use crate::peer_cache::TdxInfo;
use crate::types::NodeId;
use base64::Engine;
use std::collections::BTreeSet;
use std::sync::Arc;
use tokio::sync::RwLock;
use tracing::{debug, info};

#[derive(Clone)]
pub struct TrustedPeerRegistry {
    trusted_nodes: Arc<RwLock<BTreeSet<NodeId>>>,
}

impl TrustedPeerRegistry {
    pub fn new() -> Self {
        Self {
            trusted_nodes: Arc::new(RwLock::new(BTreeSet::new())),
        }
    }

    pub async fn mark_trusted(&self, node_id: NodeId) {
        let mut trusted = self.trusted_nodes.write().await;
        if trusted.insert(node_id) {
            info!(node_id = node_id, "Peer marked as trusted");
        }
    }

    pub async fn is_trusted(&self, node_id: NodeId) -> bool {
        self.trusted_nodes.read().await.contains(&node_id)
    }

    pub async fn trusted_count(&self) -> usize {
        self.trusted_nodes.read().await.len()
    }

    pub async fn get_trusted_nodes(&self) -> Vec<NodeId> {
        self.trusted_nodes.read().await.iter().copied().collect()
    }

    pub async fn revoke_trust(&self, node_id: NodeId) {
        let mut trusted = self.trusted_nodes.write().await;
        if trusted.remove(&node_id) {
            info!(node_id = node_id, "Peer trust revoked");
        }
    }

    pub async fn clear(&self) {
        let mut trusted = self.trusted_nodes.write().await;
        let count = trusted.len();
        trusted.clear();
        info!(count = count, "Cleared all trusted peers");
    }
}

impl Default for TrustedPeerRegistry {
    fn default() -> Self {
        Self::new()
    }
}

pub struct AttestationResult {
    pub tdx_info: TdxInfo,
    pub measurement_hash: String,
}

/// Verify peer via TDX attestation and add to trusted registry.
/// Returns TDX info for observability cache.
///
/// # Error Handling
///
/// This function returns typed errors to distinguish between transient and permanent failures:
/// - **Transient errors** (connection refused, timeout): Peer may not be ready yet, retry with backoff
/// - **Permanent errors** (attestation failed, measurement untrusted): Security failure, blacklist the peer
pub async fn verify_and_trust_peer(
    registry: &TrustedPeerRegistry,
    measurement_registry_client: &crate::attestation_hook::MeasurementRegistryClient,
    namespace: &str,
    node_id: NodeId,
    peer_ip: &std::net::Ipv4Addr,
    api_port: u16,
) -> PeerVerificationResult<AttestationResult> {
    use attestation::VerificationPolicy;
    use sha2::{Digest, Sha256};

    info!(
        peer_ip = %peer_ip,
        "Starting peer attestation verification"
    );

    // 1. Generate random nonce
    let nonce: Vec<u8> = (0..32).map(|_| rand::random::<u8>()).collect();
    let nonce_hex = hex::encode(&nonce);

    debug!(
        node_id = node_id,
        nonce_hex = %nonce_hex,
        "Generated nonce for peer attestation request"
    );

    // 2. Request attestation from peer with nonce
    let url = format!("http://{}:{}/node/attestation/{}", peer_ip, api_port, nonce_hex);

    debug!(node_id = node_id, url = %url, "Requesting attestation from peer");

    // Use a configured client with timeouts (created per-call is acceptable here since
    // this is not a hot path - only used during peer verification)
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(30))
        .connect_timeout(std::time::Duration::from_secs(10))
        .build()
        .map_err(|e| PeerVerificationError::ConnectionFailed(format!("Failed to create HTTP client: {}", e)))?;

    let response = client
        .get(&url)
        .send()
        .await
        .map_err(|e| classify_reqwest_error(e))?;

    if !response.status().is_success() {
        let status = response.status().as_u16();
        let message = response.text().await.unwrap_or_default();
        return Err(PeerVerificationError::HttpError { status, message });
    }

    let attestation_response: crate::types::AttestationResponse = response
        .json()
        .await
        .map_err(|e| PeerVerificationError::ParseError(format!("Failed to parse attestation response: {}", e)))?;

    debug!(node_id = node_id, "Received attestation response from peer");

    // 3. Parse attestation
    let quote_bytes = base64::prelude::BASE64_STANDARD
        .decode(&attestation_response.quote)
        .map_err(|e| PeerVerificationError::InvalidQuoteFormat(format!("Failed to decode quote: {}", e)))?;

    let rtmr_state = attestation::RtmrState {
        rtmr0: hex::decode(&attestation_response.rtmr_state.rtmr0)
            .map_err(|e| PeerVerificationError::InvalidQuoteFormat(format!("Failed to decode rtmr0: {}", e)))?
            .try_into()
            .map_err(|_| PeerVerificationError::InvalidQuoteFormat("Invalid rtmr0 length".to_string()))?,
        rtmr1: hex::decode(&attestation_response.rtmr_state.rtmr1)
            .map_err(|e| PeerVerificationError::InvalidQuoteFormat(format!("Failed to decode rtmr1: {}", e)))?
            .try_into()
            .map_err(|_| PeerVerificationError::InvalidQuoteFormat("Invalid rtmr1 length".to_string()))?,
        rtmr2: hex::decode(&attestation_response.rtmr_state.rtmr2)
            .map_err(|e| PeerVerificationError::InvalidQuoteFormat(format!("Failed to decode rtmr2: {}", e)))?
            .try_into()
            .map_err(|_| PeerVerificationError::InvalidQuoteFormat("Invalid rtmr2 length".to_string()))?,
        rtmr3: hex::decode(&attestation_response.rtmr_state.rtmr3)
            .map_err(|e| PeerVerificationError::InvalidQuoteFormat(format!("Failed to decode rtmr3: {}", e)))?
            .try_into()
            .map_err(|_| PeerVerificationError::InvalidQuoteFormat("Invalid rtmr3 length".to_string()))?,
    };

    let report_data = hex::decode(&attestation_response.report_data)
        .map_err(|e| PeerVerificationError::InvalidQuoteFormat(format!("Failed to decode report_data: {}", e)))?
        .try_into()
        .map_err(|v: Vec<u8>| PeerVerificationError::InvalidQuoteFormat(format!("Invalid report_data length: {}", v.len())))?;

    let attestation = attestation::TdxAttestation {
        quote: quote_bytes.clone(),
        rtmr_state: rtmr_state.clone(),
        report_data,
        timestamp: attestation_response.timestamp,
    };

    // 4. Verify TDX quote signature
    let policy = VerificationPolicy::default();
    let verification_result = attestation
        .verify(&policy)
        .map_err(|e| PeerVerificationError::AttestationFailed(format!("TDX quote verification failed: {}", e)))?;

    if !verification_result.verified {
        return Err(PeerVerificationError::AttestationFailed(
            verification_result.error.unwrap_or_else(|| "Unknown error".to_string())
        ));
    }

    info!(
        peer_ip = %peer_ip,
        "TDX quote verified"
    );

    // 5. Verify nonce binding (prevent replay attacks)
    if &report_data[..nonce.len()] != nonce.as_slice() {
        return Err(PeerVerificationError::NonceVerificationFailed(
            "Nonce not properly bound to attestation report_data".to_string()
        ));
    }

    debug!(node_id = node_id, "Nonce binding verified");

    // 6. Compute measurement hash
    let mut hasher = Sha256::new();
    hasher.update(&attestation.rtmr_state.rtmr0);
    hasher.update(&attestation.rtmr_state.rtmr1);
    hasher.update(&attestation.rtmr_state.rtmr2);
    hasher.update(&attestation.rtmr_state.rtmr3);
    let measurement_hash = hex::encode(hasher.finalize());

    debug!(
        node_id = node_id,
        measurement_hash = %measurement_hash,
        "Computed measurement hash"
    );

    // 7. Verify measurement is in registry
    let is_trusted = measurement_registry_client
        .verify_measurement(namespace, &measurement_hash)
        .await
        .map_err(|e| PeerVerificationError::ConnectionFailed(format!("Failed to verify measurement with registry: {}", e)))?;

    if !is_trusted {
        return Err(PeerVerificationError::MeasurementNotTrusted(format!(
            "Measurement hash {} not in registry namespace '{}'",
            measurement_hash, namespace
        )));
    }

    info!(
        peer_ip = %peer_ip,
        "Peer measurement verified against registry"
    );

    // 8. All checks passed - mark peer as trusted
    registry.mark_trusted(node_id).await;

    info!(
        peer_ip = %peer_ip,
        "Peer verified and trusted"
    );

    // 9. Parse quote to extract full TDX info for observability cache
    let quote = attestation::quote::parse_quote(&quote_bytes)
        .map_err(|e| PeerVerificationError::InvalidQuoteFormat(format!("Failed to parse quote for TDX info: {}", e)))?;
    let tdx_info = TdxInfo::from_attestation(&rtmr_state, &quote);

    Ok(AttestationResult {
        tdx_info,
        measurement_hash,
    })
}

/// Classify a reqwest error into the appropriate PeerVerificationError variant.
///
/// This distinguishes between transient errors (connection issues, timeouts)
/// and other errors that might indicate a problem with the peer.
fn classify_reqwest_error(e: reqwest::Error) -> PeerVerificationError {
    if e.is_connect() {
        // Connection refused, network unreachable, DNS failure, etc.
        PeerVerificationError::ConnectionFailed(e.to_string())
    } else if e.is_timeout() {
        // Request or connection timeout
        PeerVerificationError::Timeout(e.to_string())
    } else if e.is_request() {
        // Error building the request (unlikely in practice)
        PeerVerificationError::ConnectionFailed(format!("Request error: {}", e))
    } else {
        // Other errors (body errors, decode errors, etc.)
        PeerVerificationError::ParseError(e.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn test_registry_new() {
        let registry = TrustedPeerRegistry::new();
        assert_eq!(registry.trusted_count().await, 0);
    }

    #[tokio::test]
    async fn test_mark_trusted() {
        let registry = TrustedPeerRegistry::new();
        registry.mark_trusted(1).await;
        assert!(registry.is_trusted(1).await);
        assert_eq!(registry.trusted_count().await, 1);
    }

    #[tokio::test]
    async fn test_is_not_trusted() {
        let registry = TrustedPeerRegistry::new();
        assert!(!registry.is_trusted(999).await);
    }

    #[tokio::test]
    async fn test_revoke_trust() {
        let registry = TrustedPeerRegistry::new();
        registry.mark_trusted(1).await;
        assert!(registry.is_trusted(1).await);

        registry.revoke_trust(1).await;
        assert!(!registry.is_trusted(1).await);
    }

    #[tokio::test]
    async fn test_get_trusted_nodes() {
        let registry = TrustedPeerRegistry::new();
        registry.mark_trusted(1).await;
        registry.mark_trusted(2).await;
        registry.mark_trusted(3).await;

        let trusted = registry.get_trusted_nodes().await;
        assert_eq!(trusted.len(), 3);
        assert!(trusted.contains(&1));
        assert!(trusted.contains(&2));
        assert!(trusted.contains(&3));
    }

    #[tokio::test]
    async fn test_duplicate_mark_trusted() {
        let registry = TrustedPeerRegistry::new();
        registry.mark_trusted(1).await;
        registry.mark_trusted(1).await;
        assert_eq!(registry.trusted_count().await, 1);
    }
}
