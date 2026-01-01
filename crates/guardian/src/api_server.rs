//! HTTP API server for Guardian service.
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
use common::{ErrorResponse, HealthResponse};
use serde::{Deserialize, Serialize};
use std::net::SocketAddr;
use std::sync::Arc;
use tokio::net::TcpListener;
use tower_http::trace::TraceLayer;
use tracing::info;

use consensus::RaftNode;

/// Local API error wrapper (allows implementing IntoResponse).
#[derive(Debug)]
pub struct ApiError(common::ApiError);

impl From<common::ApiError> for ApiError {
    fn from(err: common::ApiError) -> Self {
        Self(err)
    }
}

impl ApiError {
    /// Create a bad request error.
    pub fn bad_request(msg: impl Into<String>) -> Self {
        Self(common::ApiError::BadRequest(msg.into()))
    }

    /// Create an internal error.
    pub fn internal(msg: impl Into<String>) -> Self {
        Self(common::ApiError::Internal(msg.into()))
    }

    /// Create a service unavailable error.
    pub fn service_unavailable(msg: impl Into<String>) -> Self {
        Self(common::ApiError::ServiceUnavailable(msg.into()))
    }
}

/// Shared application state.
#[derive(Clone)]
pub struct ApiState {
    /// This node's ID (derived from IP address).
    pub node_id: u64,
    /// RAFT consensus node (None during bootstrap).
    pub raft_node: Arc<tokio::sync::RwLock<Option<Arc<RaftNode>>>>,
    /// Verification policy for attestations.
    pub verification_policy: Arc<attestation::VerificationPolicy>,
    /// Service start time for uptime tracking.
    pub start_time: std::time::Instant,
}

impl ApiState {
    /// Create new API state with node_id (RAFT node will be set later).
    pub fn new(node_id: u64) -> Self {
        Self {
            node_id,
            raft_node: Arc::new(tokio::sync::RwLock::new(None)),
            verification_policy: Arc::new(attestation::VerificationPolicy::default()),
            start_time: std::time::Instant::now(),
        }
    }

    /// Set RAFT node after bootstrap/join completes.
    pub async fn set_raft_node(&self, raft_node: Arc<RaftNode>) {
        *self.raft_node.write().await = Some(raft_node);
    }
}

/// Generate attestation response.
#[derive(Debug, Serialize, Deserialize)]
pub struct AttestationResponse {
    /// Base64-encoded TDX quote.
    pub quote: String,
    /// RTMR measurements.
    pub rtmr_state: RtmrStateResponse,
    /// Report data (hex-encoded).
    pub report_data: String,
    /// Unix timestamp.
    pub timestamp: u64,
}

/// RTMR state response.
#[derive(Debug, Serialize, Deserialize)]
pub struct RtmrStateResponse {
    /// RTMR register 0 (hex-encoded).
    pub rtmr0: String,
    /// RTMR register 1 (hex-encoded).
    pub rtmr1: String,
    /// RTMR register 2 (hex-encoded).
    pub rtmr2: String,
    /// RTMR register 3 (hex-encoded).
    pub rtmr3: String,
}

/// Verify attestation request.
#[derive(Debug, Serialize, Deserialize)]
pub struct VerifyAttestationRequest {
    /// TDX attestation structure.
    pub attestation: attestation::TdxAttestation,
}

/// Verify attestation response.
#[derive(Debug, Serialize, Deserialize)]
pub struct VerifyAttestationResponse {
    /// Whether the attestation passed verification.
    pub verified: bool,
    /// TCB status string.
    pub tcb_status: String,
    /// Error message if verification failed.
    pub error: Option<String>,
}

/// Set log context request.
#[derive(Debug, Serialize, Deserialize)]
pub struct SetLogContextRequest {
    /// Context key to set or remove.
    pub key: String,
    /// Context value (null or empty to remove the key).
    pub value: Option<String>,
}

/// Set log context response.
#[derive(Debug, Serialize, Deserialize)]
pub struct SetLogContextResponse {
    /// Operation status.
    pub status: String,
    /// Current log context after operation.
    pub context: std::collections::HashMap<String, String>,
}

/// Start the Guardian API server.
pub async fn start_api_server(
    state: ApiState,
    bind_addr: &str,
    port: u16,
) -> anyhow::Result<()> {
    let addr: SocketAddr = format!("{}:{}", bind_addr, port).parse()?;

    // Initialize base metrics
    if let Err(e) = common::metrics::init_metrics() {
        tracing::warn!(
            "Failed to initialize base metrics (may already be initialized): {}",
            e
        );
    }
    if let Err(e) = consensus::metrics::init_raft_metrics() {
        tracing::warn!(
            "Failed to initialize RAFT metrics (may already be initialized): {}",
            e
        );
    }

    let app = create_router(state);

    info!("Starting Guardian API server on {}", addr);

    let listener = TcpListener::bind(addr).await?;
    axum::serve(listener, app).await?;

    Ok(())
}

/// Create the router with all routes.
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

/// Metrics endpoint handler.
async fn metrics_handler() -> Response {
    let metrics_text = common::metrics::gather_metrics();

    (
        StatusCode::OK,
        [("content-type", "text/plain; version=0.0.4")],
        metrics_text,
    )
        .into_response()
}

/// Health check endpoint handler.
///
/// Returns minimal node state - clients compute derived fields like `ready_for_bootstrap`.
async fn health_handler(State(state): State<ApiState>) -> Result<Json<HealthResponse>, ApiError> {
    let trusted_peers = bootstrap::TrustedPeerRegistry::get()
        .get_trusted_nodes()
        .await;

    let raft_node_guard = state.raft_node.read().await;

    let (status, term, cluster_size) = match &*raft_node_guard {
        Some(raft_node) => {
            let node_state = raft_node
                .get_node_state()
                .await
                .map_err(|e| ApiError::internal(format!("Failed to get node state: {}", e)))?;
            let metrics = raft_node.raft().metrics().borrow().clone();
            let cluster_size = metrics.membership_config.membership().voter_ids().count();
            (node_state.status, node_state.term, cluster_size)
        }
        None => ("BOOTSTRAPPING".to_string(), 0, 0),
    };

    Ok(Json(HealthResponse {
        node_id: state.node_id,
        status,
        term,
        cluster_size,
        trusted_peers,
    }))
}

/// Generate attestation endpoint handler.
///
/// GET /node/attestation/{nonce}
///
/// Generates a TDX attestation with the provided nonce embedded in the report data.
async fn generate_attestation_handler(
    Path(nonce): Path<String>,
) -> Result<Json<AttestationResponse>, ApiError> {
    // Check TDX availability
    if !attestation::Platform::is_available() {
        return Err(ApiError::service_unavailable("TDX platform not available"));
    }

    // Decode nonce from hex
    let nonce_bytes = hex::decode(&nonce)
        .map_err(|e| ApiError::bad_request(format!("Invalid hex nonce: {}", e)))?;

    // Prepare report_data (must be exactly 64 bytes)
    let mut report_data = [0u8; 64];
    if nonce_bytes.len() > 64 {
        return Err(ApiError::bad_request("Nonce must be 64 bytes or less"));
    }
    report_data[..nonce_bytes.len()].copy_from_slice(&nonce_bytes);

    // Generate attestation
    let attestation = attestation::TdxAttestation::generate(&report_data)
        .map_err(|e| ApiError::internal(format!("Failed to generate attestation: {}", e)))?;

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

/// Verify attestation endpoint handler.
///
/// POST /node/verify
///
/// Verifies a TDX attestation against the node's verification policy.
async fn verify_attestation_handler(
    State(state): State<ApiState>,
    Json(req): Json<VerifyAttestationRequest>,
) -> Result<Json<VerifyAttestationResponse>, ApiError> {
    let result = req
        .attestation
        .verify(&state.verification_policy)
        .map_err(|e| ApiError::internal(format!("Verification error: {}", e)))?;

    let response = VerifyAttestationResponse {
        verified: result.verified,
        tcb_status: result.tcb_status,
        error: result.error,
    };

    Ok(Json(response))
}

/// Set log context endpoint handler.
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
        return Err(ApiError::bad_request(e.to_string()));
    }

    // Get updated context
    let context = common::logging::get_log_context();

    let response = SetLogContextResponse {
        status: "ok".to_string(),
        context,
    };

    Ok(Json(response))
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let inner = &self.0;
        let status = match inner.status_code() {
            400 => StatusCode::BAD_REQUEST,
            404 => StatusCode::NOT_FOUND,
            500 => StatusCode::INTERNAL_SERVER_ERROR,
            503 => StatusCode::SERVICE_UNAVAILABLE,
            _ => StatusCode::INTERNAL_SERVER_ERROR,
        };

        // Log internal errors
        if let common::ApiError::Internal(ref msg) = inner {
            tracing::error!("Internal error: {}", msg);
        }

        let body = ErrorResponse::new(inner.client_message());
        (status, Json(body)).into_response()
    }
}
