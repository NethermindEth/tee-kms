//! API types and state for Guardian service.
//!
//! This module provides shared types used by the Guardian API:
//! - [`ApiState`] - Shared application state
//! - [`ApiError`] - Error type with proper HTTP response handling
//! - Request/Response types for logging endpoints

use axum::{
    http::StatusCode,
    response::{IntoResponse, Response},
    Json,
};
use common::ErrorResponse;
use serde::{Deserialize, Serialize};
use std::sync::Arc;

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
