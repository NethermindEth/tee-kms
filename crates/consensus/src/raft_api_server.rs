//! RAFT HTTP API server for OpenRaft RPC.
//!
//! This module provides the HTTP endpoints required by OpenRaft's network layer:
//! - `/raft-append` - AppendEntries RPC
//! - `/raft-vote` - Vote RPC  
//! - `/raft-snapshot` - InstallSnapshot RPC
//!
//! Gossip, peer cache, and other guardian-specific endpoints are in the bootstrap crate.

use axum::{
    extract::{Json, State},
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::post,
    Router,
};
use openraft::raft::{
    AppendEntriesRequest, AppendEntriesResponse, InstallSnapshotRequest,
    InstallSnapshotResponse, VoteRequest, VoteResponse,
};
use std::net::SocketAddr;
use std::sync::Arc;
use tokio::net::TcpListener;
use tower_http::trace::TraceLayer;
use tracing::info;

use crate::types::TypeConfig;
use crate::RaftNode;

/// State for the RAFT API server.
#[derive(Clone)]
pub struct RaftApiState {
    /// The RAFT node (set after bootstrap).
    pub raft_node: Arc<tokio::sync::RwLock<Option<Arc<RaftNode>>>>,
}

impl RaftApiState {
    /// Create a new state with no RAFT node.
    pub fn new() -> Self {
        Self {
            raft_node: Arc::new(tokio::sync::RwLock::new(None)),
        }
    }

    /// Set the RAFT node after bootstrap.
    pub async fn set_raft_node(&self, raft_node: Arc<RaftNode>) {
        *self.raft_node.write().await = Some(raft_node);
    }
}

impl Default for RaftApiState {
    fn default() -> Self {
        Self::new()
    }
}

/// Start the RAFT API server.
pub async fn start_raft_api_server(
    state: RaftApiState,
    bind_addr: &str,
    port: u16,
) -> anyhow::Result<()> {
    let addr: SocketAddr = format!("{}:{}", bind_addr, port).parse()?;

    let app = create_router(state);

    info!("Starting RAFT API server on {}", addr);

    let listener = TcpListener::bind(addr).await?;
    axum::serve(listener, app).await?;

    Ok(())
}

macro_rules! require_raft {
    ($state:expr) => {{
        let guard = $state.raft_node.read().await;
        match &*guard {
            Some(node) => node.clone(),
            None => return Err(RaftApiError::Bootstrapping),
        }
    }};
}

fn create_router(state: RaftApiState) -> Router {
    Router::new()
        // RAFT RPC endpoints (used by OpenRaft network layer)
        .route("/raft-append", post(append_entries_handler))
        .route("/raft-vote", post(vote_handler))
        .route("/raft-snapshot", post(install_snapshot_handler))
        .layer(TraceLayer::new_for_http())
        .with_state(state)
}

async fn append_entries_handler(
    State(state): State<RaftApiState>,
    Json(req): Json<AppendEntriesRequest<TypeConfig>>,
) -> Result<Json<AppendEntriesResponse<crate::NodeId>>, RaftApiError> {
    let raft_node = require_raft!(state);
    
    let resp = raft_node
        .raft()
        .append_entries(req)
        .await
        .map_err(|e| RaftApiError::Internal(format!("AppendEntries failed: {}", e)))?;

    Ok(Json(resp))
}

async fn vote_handler(
    State(state): State<RaftApiState>,
    Json(req): Json<VoteRequest<crate::NodeId>>,
) -> Result<Json<VoteResponse<crate::NodeId>>, RaftApiError> {
    let raft_node = require_raft!(state);
    
    let resp = raft_node
        .raft()
        .vote(req)
        .await
        .map_err(|e| RaftApiError::Internal(format!("Vote failed: {}", e)))?;

    Ok(Json(resp))
}

async fn install_snapshot_handler(
    State(state): State<RaftApiState>,
    Json(req): Json<InstallSnapshotRequest<TypeConfig>>,
) -> Result<Json<InstallSnapshotResponse<crate::NodeId>>, RaftApiError> {
    let raft_node = require_raft!(state);
    
    let resp = raft_node
        .raft()
        .install_snapshot(req)
        .await
        .map_err(|e| RaftApiError::Internal(format!("InstallSnapshot failed: {}", e)))?;

    Ok(Json(resp))
}

/// Expose router for testing.
#[cfg(test)]
pub fn test_router(state: RaftApiState) -> Router {
    create_router(state)
}

/// RAFT API error type.
#[derive(Debug)]
pub enum RaftApiError {
    /// Bad request
    BadRequest(String),
    /// Internal server error
    Internal(String),
    /// Node is bootstrapping
    Bootstrapping,
}

impl IntoResponse for RaftApiError {
    fn into_response(self) -> Response {
        let (status, message) = match self {
            RaftApiError::BadRequest(msg) => {
                tracing::warn!("Bad request: {}", msg);
                (StatusCode::BAD_REQUEST, msg)
            }
            RaftApiError::Internal(msg) => {
                tracing::error!("Internal error: {}", msg);
                (StatusCode::INTERNAL_SERVER_ERROR, msg)
            }
            RaftApiError::Bootstrapping => {
                (StatusCode::SERVICE_UNAVAILABLE, "Node is bootstrapping".to_string())
            }
        };

        let body = serde_json::json!({
            "error": message
        });

        (status, Json(body)).into_response()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_raft_api_state_new() {
        let state = RaftApiState::new();
        // Should start with no raft node
        assert!(state.raft_node.try_read().unwrap().is_none());
    }

    #[test]
    fn test_raft_api_error_bad_request() {
        let error = RaftApiError::BadRequest("test error".to_string());
        let response = error.into_response();
        assert_eq!(response.status(), StatusCode::BAD_REQUEST);
    }

    #[test]
    fn test_raft_api_error_internal() {
        let error = RaftApiError::Internal("test error".to_string());
        let response = error.into_response();
        assert_eq!(response.status(), StatusCode::INTERNAL_SERVER_ERROR);
    }

    #[test]
    fn test_raft_api_error_bootstrapping() {
        let error = RaftApiError::Bootstrapping;
        let response = error.into_response();
        assert_eq!(response.status(), StatusCode::SERVICE_UNAVAILABLE);
    }
}
