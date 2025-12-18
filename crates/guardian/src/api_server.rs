//! HTTP API server for Guardian service
//!
//! Main entrypoint that provides all Guardian API endpoints:
//! - `/metrics` - Prometheus metrics scraping
//! - `/health` - Health check
//! - `/consensus/status` - Cluster status information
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
    /// RAFT consensus node
    pub raft_node: Arc<RaftNode>,
    /// Verification policy for attestations
    pub verification_policy: Arc<attestation::VerificationPolicy>,
    /// Service start time for uptime tracking
    pub start_time: std::time::Instant,
}

/// Health check response
#[derive(Debug, Serialize, Deserialize)]
pub struct HealthResponse {
    /// Service status (e.g., "healthy")
    pub status: String,
    /// Uptime in seconds since service start
    pub uptime_seconds: u64,
    /// RAFT node identifier
    pub node_id: u64,
    /// Whether TDX attestation is available
    pub tdx_available: bool,
}

/// Cluster status response
#[derive(Debug, Serialize, Deserialize)]
pub struct ConsensusStatusResponse {
    /// RAFT node identifier
    pub node_id: u64,
    /// Whether this node is the cluster leader
    pub is_leader: bool,
    /// Current RAFT term
    pub term: u64,
    /// Number of nodes in the cluster
    pub cluster_size: usize,
    /// Whether consensus is healthy
    pub healthy: bool,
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

/// Start the Guardian API server
pub async fn start_api_server(
    raft_node: Arc<RaftNode>,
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
    
    let state = ApiState {
        raft_node,
        verification_policy: Arc::new(attestation::VerificationPolicy::default()),
        start_time: std::time::Instant::now(),
    };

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
        .route("/consensus/status", get(consensus_status_handler))
        .route("/node/attestation/:nonce", get(generate_attestation_handler))
        .route("/node/verify", post(verify_attestation_handler))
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
    let uptime = state.start_time.elapsed().as_secs();
    
    // Update health metrics
    common::metrics::NODE_UPTIME_SECONDS.set(uptime as i64);
    common::metrics::LAST_HEALTH_CHECK.set(
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64,
    );

    let response = HealthResponse {
        status: "healthy".to_string(),
        uptime_seconds: uptime,
        node_id: state.raft_node.node_id(),
        tdx_available: attestation::Platform::is_available(),
    };

    Ok(Json(response))
}

/// Consensus status endpoint handler
async fn consensus_status_handler(
    State(state): State<ApiState>,
) -> Result<Json<ConsensusStatusResponse>, ApiError> {
    let cluster_status = state
        .raft_node
        .get_cluster_status()
        .await
        .map_err(|e| ApiError::Internal(format!("Failed to get cluster status: {}", e)))?;

    let is_leader = state.raft_node.is_leader().await;

    // Update RAFT metrics
    consensus::metrics::RAFT_TERM.set(cluster_status.term as i64);
    consensus::metrics::RAFT_CLUSTER_SIZE.set(cluster_status.nodes.len() as i64);
    consensus::metrics::RAFT_IS_LEADER.set(if is_leader { 1 } else { 0 });

    let response = ConsensusStatusResponse {
        node_id: state.raft_node.node_id(),
        is_leader,
        term: cluster_status.term,
        cluster_size: cluster_status.nodes.len(),
        healthy: cluster_status.healthy,
    };

    Ok(Json(response))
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

/// API error type
#[derive(Debug)]
pub enum ApiError {
    /// Invalid request parameters
    BadRequest(String),
    /// Internal server error
    Internal(String),
    /// Service temporarily unavailable
    ServiceUnavailable(String),
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let (status, message) = match self {
            ApiError::BadRequest(msg) => {
                tracing::warn!("Bad request: {}", msg);
                (StatusCode::BAD_REQUEST, msg)
            }
            ApiError::Internal(msg) => {
                tracing::error!("Internal error: {}", msg);
                (StatusCode::INTERNAL_SERVER_ERROR, msg)
            }
            ApiError::ServiceUnavailable(msg) => {
                tracing::error!("Service unavailable: {}", msg);
                (StatusCode::SERVICE_UNAVAILABLE, msg)
            }
        };

        let body = serde_json::json!({
            "error": message
        });

        (status, Json(body)).into_response()
    }
}
