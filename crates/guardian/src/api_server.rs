//! HTTP API server for Guardian service
//!
//! Main entrypoint that provides all Guardian API endpoints:
//! - `/metrics` - Prometheus metrics scraping
//! - `/health` - Health check (returns node status and term)
//! - `/node/attestation/{nonce}` - Generate TDX attestation with nonce

use axum::{
    extract::{Path, State},
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use serde::{Deserialize, Serialize};
use std::net::SocketAddr;
use std::sync::Arc;
use tokio::net::TcpListener;
use tower_http::trace::TraceLayer;
use tracing::info;

use consensus::RaftNode;

/// Shared application state
#[derive(Clone)]
pub struct ApiState {
    /// RAFT consensus node (None during bootstrap)
    pub raft_node: Arc<tokio::sync::RwLock<Option<Arc<RaftNode>>>>,
    /// Verification policy for attestations
    pub verification_policy: Arc<attestation::VerificationPolicy>,
    /// Service start time for uptime tracking
    pub start_time: std::time::Instant,
}

impl ApiState {
    /// Create new API state (RAFT node will be set later)
    pub fn new() -> Self {
        Self {
            raft_node: Arc::new(tokio::sync::RwLock::new(None)),
            verification_policy: Arc::new(attestation::VerificationPolicy::default()),
            start_time: std::time::Instant::now(),
        }
    }

    /// Set RAFT node after bootstrap/join completes
    pub async fn set_raft_node(&self, raft_node: Arc<RaftNode>) {
        *self.raft_node.write().await = Some(raft_node);
    }
}

/// Health check response
#[derive(Debug, Serialize, Deserialize)]
pub struct HealthResponse {
    /// Node lifecycle state: BOOTSTRAPPING | INVALID | LEARNER | FOLLOWER | CANDIDATE | LEADER
    pub status: String,
    /// Current RAFT term
    pub term: u64,
    /// Number of nodes in cluster
    pub cluster_size: usize,
    /// Current leader ID (if known)
    #[serde(skip_serializing_if = "Option::is_none")]
    pub leader_id: Option<u64>,
}

/// Generate attestation response
#[derive(Debug, Serialize, Deserialize)]
pub struct AttestationResponse {
    /// Base64-encoded TDX quote
    pub quote: String,
    /// RTMR measurements
    pub rtmr_state: RtmrStateResponse,
    /// Report data (hex-encoded)
    pub report_data: String,
    /// Unix timestamp
    pub timestamp: u64,
}

/// RTMR state response
#[derive(Debug, Serialize, Deserialize)]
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

/// Verify attestation request
#[derive(Debug, Serialize, Deserialize)]
pub struct VerifyAttestationRequest {
    /// TDX attestation structure
    pub attestation: attestation::TdxAttestation,
}

/// Verify attestation response
#[derive(Debug, Serialize, Deserialize)]
pub struct VerifyAttestationResponse {
    /// Whether the attestation passed verification
    pub verified: bool,
    /// TCB status string
    pub tcb_status: String,
    /// Error message if verification failed
    pub error: Option<String>,
}

/// Set log context request
#[derive(Debug, Serialize, Deserialize)]
pub struct SetLogContextRequest {
    /// Context key to set or remove
    pub key: String,
    /// Context value (null or empty to remove the key)
    pub value: Option<String>,
}

/// Set log context response
#[derive(Debug, Serialize, Deserialize)]
pub struct SetLogContextResponse {
    /// Operation status
    pub status: String,
    /// Current log context after operation
    pub context: std::collections::HashMap<String, String>,
}

/// Start the Guardian API server
pub async fn start_api_server(
    state: ApiState,
    bind_addr: &str,
    port: u16,
) -> anyhow::Result<()> {
    let addr: SocketAddr = format!("{}:{}", bind_addr, port).parse()?;

    // Initialize base metrics
    if let Err(e) = common::metrics::init_metrics() {
        tracing::warn!("Failed to initialize base metrics (may already be initialized): {}", e);
    }
    if let Err(e) = consensus::metrics::init_raft_metrics() {
        tracing::warn!("Failed to initialize RAFT metrics (may already be initialized): {}", e);
    }

    let app = create_router(state);

    info!("Starting Guardian API server on {}", addr);

    let listener = TcpListener::bind(addr).await?;
    axum::serve(listener, app).await?;

    Ok(())
}

/// Create the router with all routes
fn create_router(state: ApiState) -> Router {
    Router::new()
        .route("/metrics", get(metrics_handler))
        .route("/health", get(health_handler))
        .route("/node/attestation/:nonce", get(generate_attestation_handler))
        .route("/node/verify", post(verify_attestation_handler))
        .route("/logging/set-context", post(set_log_context_handler))
        .layer(TraceLayer::new_for_http())
        .with_state(state)
}

/// Metrics endpoint handler
async fn metrics_handler() -> Response {
    let metrics_text = common::metrics::gather_metrics();
    
    (
        StatusCode::OK,
        [("content-type", "text/plain; version=0.0.4")],
        metrics_text,
    )
        .into_response()
}

/// Health check endpoint handler
async fn health_handler(State(state): State<ApiState>) -> Result<Json<HealthResponse>, ApiError> {
    let raft_node_guard = state.raft_node.read().await;
    
    match &*raft_node_guard {
        Some(raft_node) => {
            // RAFT initialized - return full status
            let node_state = raft_node.get_node_state().await
                .map_err(|e| ApiError::Internal(format!("Failed to get node state: {}", e)))?;
            
            let metrics = raft_node.raft().metrics().borrow().clone();
            let membership = metrics.membership_config.membership();
            let cluster_size = membership.voter_ids().count();
            
            Ok(Json(HealthResponse {
                status: node_state.status,
                term: node_state.term,
                cluster_size,
                leader_id: metrics.current_leader,
            }))
        }
        None => {
            // Bootstrapping - return minimal status
            Ok(Json(HealthResponse {
                status: "BOOTSTRAPPING".to_string(),
                term: 0,
                cluster_size: 0,
                leader_id: None,
            }))
        }
    }
}

/// Generate attestation endpoint handler
///
/// GET /node/attestation/{nonce}
///
/// Generates a TDX attestation with the provided nonce embedded in the report data.
async fn generate_attestation_handler(
    Path(nonce): Path<String>,
) -> Result<Json<AttestationResponse>, ApiError> {
    // Check TDX availability
    if !attestation::Platform::is_available() {
        return Err(ApiError::ServiceUnavailable(
            "TDX platform not available".to_string(),
        ));
    }

    // Decode nonce from hex
    let nonce_bytes = hex::decode(&nonce)
        .map_err(|e| ApiError::BadRequest(format!("Invalid hex nonce: {}", e)))?;

    // Prepare report_data (must be exactly 64 bytes)
    let mut report_data = [0u8; 64];
    if nonce_bytes.len() > 64 {
        return Err(ApiError::BadRequest(
            "Nonce must be 64 bytes or less".to_string(),
        ));
    }
    report_data[..nonce_bytes.len()].copy_from_slice(&nonce_bytes);
    
    // Generate attestation
    let attestation = attestation::TdxAttestation::generate(&report_data)
        .map_err(|e| ApiError::Internal(format!("Failed to generate attestation: {}", e)))?;

    use base64::Engine;
    
    let response = AttestationResponse {
        quote: base64::prelude::BASE64_STANDARD.encode(&attestation.quote),
        rtmr_state: RtmrStateResponse {
            rtmr0: hex::encode(attestation.rtmr_state.rtmr0),
            rtmr1: hex::encode(attestation.rtmr_state.rtmr1),
            rtmr2: hex::encode(attestation.rtmr_state.rtmr2),
            rtmr3: hex::encode(attestation.rtmr_state.rtmr3),
        },
        report_data: hex::encode(attestation.report_data),
        timestamp: attestation.timestamp,
    };

    Ok(Json(response))
}

/// Verify attestation endpoint handler
///
/// POST /node/verify
///
/// Verifies a TDX attestation against the node's verification policy.
async fn verify_attestation_handler(
    State(state): State<ApiState>,
    Json(req): Json<VerifyAttestationRequest>,
) -> Result<Json<VerifyAttestationResponse>, ApiError> {
    let result = req.attestation.verify(&state.verification_policy)
        .map_err(|e| ApiError::Internal(format!("Verification error: {}", e)))?;

    let response = VerifyAttestationResponse {
        verified: result.verified,
        tcb_status: result.tcb_status,
        error: result.error,
    };

    Ok(Json(response))
}

/// Set log context endpoint handler
///
/// POST /logging/set-context
///
/// Sets or removes a dynamic log context attribute.
/// If value is null or empty, the key will be removed from context.
///
/// Rate limited to 10 calls/second with max 10 keys.
async fn set_log_context_handler(
    Json(req): Json<SetLogContextRequest>,
) -> Result<Json<SetLogContextResponse>, ApiError> {
    // Set or remove the log context attribute (rate limited)
    if let Err(e) = common::logging::set_log_context(req.key.clone(), req.value) {
        return Err(ApiError::BadRequest(e.to_string()));
    }
    
    // Get updated context
    let context = common::logging::get_log_context();
    
    let response = SetLogContextResponse {
        status: "ok".to_string(),
        context,
    };
    
    Ok(Json(response))
}

/// API error type
///
/// # Security Considerations
///
/// Internal errors are logged with full details but return sanitized messages to clients.
/// This prevents leaking implementation details, file paths, or stack traces that could
/// aid attackers. The logged error includes a correlation ID that can be used for
/// support investigations.
///
/// Error response format:
/// - `BadRequest`: Returns the provided message (should be user-safe)
/// - `Internal`: Returns generic message + error_id for correlation
/// - `ServiceUnavailable`: Returns the provided message (should be user-safe)
/// - `Bootstrapping`: Returns fixed message
#[derive(Debug)]
pub enum ApiError {
    /// Invalid request parameters - message is safe to expose to clients
    BadRequest(String),
    /// Internal server error - message will be logged but NOT exposed to clients
    Internal(String),
    /// Service temporarily unavailable - message is safe to expose to clients
    ServiceUnavailable(String),
    /// Node is bootstrapping
    Bootstrapping,
}

impl ApiError {
    /// Generate a unique error ID for log correlation.
    ///
    /// Format: 8 hex characters from current timestamp + random component.
    /// This is short enough to include in error responses while being
    /// unique enough for practical correlation.
    fn generate_error_id() -> String {
        use std::time::{SystemTime, UNIX_EPOCH};
        
        let timestamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        
        // Use lower bits of nanosecond timestamp for reasonable uniqueness
        format!("{:08x}", (timestamp & 0xFFFF_FFFF) as u32)
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let (status, message) = match self {
            ApiError::BadRequest(msg) => {
                // Bad request errors are client errors - safe to return the message
                // as it describes what the client did wrong (e.g., "Invalid hex nonce")
                tracing::warn!("Bad request: {}", msg);
                (StatusCode::BAD_REQUEST, msg)
            }
            ApiError::Internal(internal_msg) => {
                // SECURITY: Internal errors may contain sensitive information:
                // - File paths revealing system structure
                // - Database connection details
                // - Stack traces showing implementation
                // - Internal service names/addresses
                //
                // We log the full error for debugging but return a generic message.
                // The error_id allows correlating client reports with server logs.
                let error_id = Self::generate_error_id();
                tracing::error!(
                    error_id = %error_id,
                    "Internal error: {}",
                    internal_msg
                );
                (
                    StatusCode::INTERNAL_SERVER_ERROR,
                    format!("Internal server error (error_id: {})", error_id),
                )
            }
            ApiError::ServiceUnavailable(msg) => {
                // Service unavailable messages describe operational state,
                // not internal implementation - safe to return
                tracing::warn!("Service unavailable: {}", msg);
                (StatusCode::SERVICE_UNAVAILABLE, msg)
            }
            ApiError::Bootstrapping => {
                (StatusCode::SERVICE_UNAVAILABLE, "Node is bootstrapping".to_string())
            }
        };

        let body = serde_json::json!({
            "error": message
        });

        (status, Json(body)).into_response()
    }
}
