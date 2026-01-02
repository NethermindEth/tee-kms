//! HTTP API server for Guardian service.
//!
//! Main entrypoint that provides Guardian API endpoints:
//! - `/metrics` - Prometheus metrics scraping
//! - `/health` - Health check (returns node status and term)
//! - `/logging/set-context` - Dynamic log context management
//!
//! Note: Attestation and peer discovery endpoints are in the bootstrap crate's
//! GuardianNodeApi (`/guardian_node/*`).

use axum::{
    extract::State,
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use common::ErrorResponse;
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
    /// Create an internal error.
    pub fn internal(msg: impl Into<String>) -> Self {
        Self(common::ApiError::Internal(msg.into()))
    }

    /// Create a bad request error.
    pub fn bad_request(msg: impl Into<String>) -> Self {
        Self(common::ApiError::BadRequest(msg.into()))
    }
}

/// Shared application state.
#[derive(Clone)]
pub struct ApiState {
    /// This node's ID (derived from IP address).
    pub node_id: u64,
    /// RAFT consensus node (None during bootstrap).
    pub raft_node: Arc<tokio::sync::RwLock<Option<Arc<RaftNode>>>>,
    /// Service start time for uptime tracking.
    pub start_time: std::time::Instant,
}

impl ApiState {
    /// Create new API state with node_id (RAFT node will be set later).
    pub fn new(node_id: u64) -> Self {
        Self {
            node_id,
            raft_node: Arc::new(tokio::sync::RwLock::new(None)),
            start_time: std::time::Instant::now(),
        }
    }

    /// Set RAFT node after bootstrap/join completes.
    pub async fn set_raft_node(&self, raft_node: Arc<RaftNode>) {
        *self.raft_node.write().await = Some(raft_node);
    }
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
async fn health_handler(State(state): State<ApiState>) -> Result<Json<common::HealthResponse>, ApiError> {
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

    Ok(Json(common::HealthResponse {
        node_id: state.node_id,
        status,
        term,
        cluster_size,
        trusted_peers,
    }))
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
