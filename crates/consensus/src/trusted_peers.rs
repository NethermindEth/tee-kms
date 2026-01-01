//! Trusted peer registry and attestation-based admission control.
//!
//! # Security Architecture
//!
//! The [`TrustedPeerRegistry`] is the **sole authority** for cluster membership.
//! A node can only participate in RAFT consensus if its `NodeId` is in this registry.
//!
//! ```text
//!                    ┌─────────────────────┐
//!                    │  TrustedPeerRegistry │
//!                    │    (in-memory set)   │
//!                    └──────────┬──────────┘
//!                               │
//!            ┌──────────────────┼──────────────────┐
//!            │                  │                  │
//!            ▼                  ▼                  ▼
//!     ┌────────────┐    ┌────────────┐    ┌────────────┐
//!     │   Router   │    │  RaftNode  │    │  PeerGossip│
//!     │ (RPC gate) │    │ (join req) │    │ (advertise)│
//!     └────────────┘    └────────────┘    └────────────┘
//! ```
//!
//! # Admission Flow
//!
//! New nodes are admitted via [`verify_and_trust_peer`]:
//!
//! 1. **Nonce challenge**: Generate random 32-byte nonce
//! 2. **Attestation request**: Send nonce to candidate, receive TDX quote
//! 3. **Quote verification**: Verify Intel DCAP signature chain
//! 4. **Nonce binding**: Verify nonce is in quote's `report_data` (replay protection)
//! 5. **Measurement check**: Verify RTMRs against measurement registry whitelist
//! 6. **Admission**: Call `registry.mark_trusted(node_id)`
//!
//! # Error Handling Strategy
//!
//! Errors from [`verify_and_trust_peer`] are categorized (see [`PeerVerificationError`]):
//!
//! - **Transient** (retry with backoff): Connection refused, timeout, HTTP errors
//! - **Permanent** (blacklist peer): Invalid signature, nonce mismatch, malformed quote
//! - **Policy** (log and skip): Measurement not in whitelist (legitimate but untrusted code)
//!
//! # Thread Safety
//!
//! The registry uses `Arc<RwLock<BTreeSet>>` for concurrent access from multiple
//! async tasks. All methods are `async` and acquire appropriate locks.

use crate::error::{PeerVerificationError, PeerVerificationResult};
use crate::peer_cache::TdxInfo;
use crate::types::NodeId;
use base64::Engine;
use std::collections::BTreeSet;
use std::sync::Arc;
use tokio::sync::RwLock;
use tracing::{debug, info};

/// In-memory registry of attested peer node IDs.
///
/// This is the **single source of truth** for cluster membership authorization.
/// The [`Router`](crate::network::Router) checks this before sending any RPC,
/// and [`RaftNode`](crate::raft_node::RaftNode) checks this before processing join requests.
///
/// # Persistence
///
/// The registry is **not persisted** - it's rebuilt on each boot via mutual attestation
/// during cluster formation. This is intentional: trust is based on live attestation,
/// not cached state that could become stale.
///
/// # Concurrency
///
/// Clone is cheap (Arc clone). All instances share the same underlying set.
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

/// Result of successful peer attestation verification.
///
/// Returned by [`verify_and_trust_peer`] on success. Contains extracted
/// TDX information for observability/debugging purposes.
pub struct AttestationResult {
    /// Parsed TDX quote information (TCB levels, SVNs, etc.)
    pub tdx_info: TdxInfo,
    /// SHA256 hash of concatenated RTMRs (hex-encoded)
    pub measurement_hash: String,
}

/// Verify a peer's TDX attestation and add to trusted registry on success.
///
/// This is the **critical security function** for cluster admission. It implements
/// a challenge-response attestation protocol with nonce binding to prevent replay attacks.
///
/// # Protocol Flow
///
/// ```text
/// Verifier (us)                         Candidate (peer)
///     │                                      │
///     │──── GET /node/attestation/{nonce} ──▶│
///     │                                      │ Generate TDX quote
///     │                                      │ with nonce in report_data
///     │◀─── AttestationResponse ────────────│
///     │                                      │
///     │ 1. Verify DCAP signature             │
///     │ 2. Check nonce binding               │
///     │ 3. Query measurement registry        │
///     │ 4. mark_trusted(node_id)             │
/// ```
///
/// # Security Properties
///
/// - **Freshness**: Random nonce prevents replay of old attestations
/// - **Binding**: Nonce in `report_data` is cryptographically bound to quote
/// - **Integrity**: Intel DCAP signature proves quote came from genuine TDX CPU
/// - **Authorization**: Measurement registry whitelist controls allowed code
///
/// # Error Handling
///
/// Returns [`PeerVerificationError`] with categorized errors:
/// - **Transient** (retry): `ConnectionFailed`, `Timeout`, `HttpError`
/// - **Blacklist** (security): `AttestationFailed`, `NonceVerificationFailed`, `InvalidQuoteFormat`
/// - **Skip** (policy): `MeasurementNotTrusted`
///
/// Use [`PeerVerificationError::should_blacklist()`] to determine response.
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

/// Classify HTTP client errors for retry/blacklist decisions.
///
/// Connection and timeout errors are transient (retry). Other errors
/// (body decode, TLS, etc.) are treated as parse errors.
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

    #[tokio::test]
    async fn test_clear_registry() {
        let registry = TrustedPeerRegistry::new();
        registry.mark_trusted(1).await;
        registry.mark_trusted(2).await;
        registry.mark_trusted(3).await;
        assert_eq!(registry.trusted_count().await, 3);

        registry.clear().await;
        assert_eq!(registry.trusted_count().await, 0);
        assert!(!registry.is_trusted(1).await);
    }

    #[tokio::test]
    async fn test_registry_clone_shares_state() {
        let registry1 = TrustedPeerRegistry::new();
        let registry2 = registry1.clone();

        // Modify via clone
        registry2.mark_trusted(42).await;

        // Original sees the change
        assert!(registry1.is_trusted(42).await);
    }

    #[tokio::test]
    async fn test_revoke_nonexistent_does_not_panic() {
        let registry = TrustedPeerRegistry::new();
        // Should not panic
        registry.revoke_trust(999).await;
        assert_eq!(registry.trusted_count().await, 0);
    }

    // ========================================================================
    // PeerVerificationError tests
    // ========================================================================

    #[test]
    fn test_peer_verification_error_should_blacklist() {
        use crate::error::PeerVerificationError;

        // Should blacklist
        assert!(PeerVerificationError::AttestationFailed("test".into()).should_blacklist());
        assert!(PeerVerificationError::NonceVerificationFailed("test".into()).should_blacklist());
        assert!(PeerVerificationError::InvalidQuoteFormat("test".into()).should_blacklist());

        // Should NOT blacklist
        assert!(!PeerVerificationError::ConnectionFailed("test".into()).should_blacklist());
        assert!(!PeerVerificationError::Timeout("test".into()).should_blacklist());
        assert!(!PeerVerificationError::HttpError { status: 500, message: "test".into() }.should_blacklist());
        assert!(!PeerVerificationError::ParseError("test".into()).should_blacklist());
        assert!(!PeerVerificationError::MeasurementNotTrusted("test".into()).should_blacklist());
    }

    // ========================================================================
    // AttestationResult tests
    // ========================================================================

    #[test]
    fn test_attestation_result_fields() {
        let tdx_info = TdxInfo {
            rtmr0: common::Bytes48::from([0u8; 48]),
            rtmr1: common::Bytes48::from([1u8; 48]),
            rtmr2: common::Bytes48::from([2u8; 48]),
            rtmr3: common::Bytes48::from([3u8; 48]),
            mr_td: common::Bytes48::from([4u8; 48]),
            mr_seam: common::Bytes48::from([5u8; 48]),
            mrsigner_seam: common::Bytes48::from([6u8; 48]),
            tcb_svn: [0u8; 16],
            td_attributes: [0u8; 8],
            xfam: [0u8; 8],
            vendor_id: [0u8; 16],
            quote_version: 4,
            mr_servicetd: None,
            tee_tcb_svn2: None,
        };

        let result = AttestationResult {
            tdx_info: tdx_info.clone(),
            measurement_hash: "abc123".to_string(),
        };

        assert_eq!(result.measurement_hash, "abc123");
        assert_eq!(result.tdx_info.quote_version, 4);
    }

    // ========================================================================
    // Registry concurrent access tests
    // ========================================================================

    #[tokio::test]
    async fn test_registry_concurrent_modifications() {
        let registry = TrustedPeerRegistry::new();
        
        // Spawn multiple tasks that modify the registry concurrently
        let mut handles = vec![];
        for i in 0..10 {
            let r = registry.clone();
            handles.push(tokio::spawn(async move {
                r.mark_trusted(i).await;
            }));
        }

        // Wait for all tasks
        for h in handles {
            h.await.unwrap();
        }

        // All should be trusted
        assert_eq!(registry.trusted_count().await, 10);
    }

    #[tokio::test]
    async fn test_registry_concurrent_read_write() {
        let registry = TrustedPeerRegistry::new();
        registry.mark_trusted(1).await;

        // Spawn writers concurrently
        let mut write_handles = vec![];
        for i in 2..10 {
            let r = registry.clone();
            write_handles.push(tokio::spawn(async move {
                r.mark_trusted(i).await;
            }));
        }

        // Spawn readers concurrently
        let mut read_handles = vec![];
        for _ in 0..10 {
            let r = registry.clone();
            read_handles.push(tokio::spawn(async move {
                r.is_trusted(1).await
            }));
        }

        // Wait for all write tasks
        for h in write_handles {
            h.await.unwrap();
        }

        // Wait for all read tasks - all should return true
        for h in read_handles {
            // Note: may or may not see node 1 depending on timing,
            // but we're mainly testing that concurrent access doesn't panic
            let _ = h.await.unwrap();
        }

        // Original node should still be trusted
        assert!(registry.is_trusted(1).await);
    }
}
