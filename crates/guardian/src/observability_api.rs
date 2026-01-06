//! Public observability endpoints on isolated port.
//!
//! Provides health check and status endpoints for monitoring.

use axum::{routing::get, Json, Router};
use serde::Serialize;
use std::net::SocketAddr;
use tokio::net::TcpListener;
use tower_http::trace::TraceLayer;
use tracing::info;

/// Shared state for observability API.
#[derive(Clone, Default)]
pub struct ObservabilityState {}

impl ObservabilityState {
    /// Create new observability state.
    pub fn new() -> Self {
        Self {}
    }
}

/// Health check response.
#[derive(Debug, Serialize)]
pub struct HealthResponse {
    /// Service status
    pub status: String,
    /// Service name
    pub service: String,
}

/// Start the observability API server.
pub async fn start_observability_api(
    _state: ObservabilityState,
    bind_addr: &str,
    port: u16,
) -> anyhow::Result<()> {
    let addr: SocketAddr = format!("{}:{}", bind_addr, port).parse()?;

    let app = Router::new()
        .route("/health", get(health))
        .route("/ready", get(ready))
        .layer(TraceLayer::new_for_http());

    info!(
        "Starting observability API server on {} (workers: {})",
        addr,
        common::config::OBSERVABILITY_API_WORKERS
    );

    let listener = TcpListener::bind(addr).await?;
    axum::serve(listener, app).await?;

    Ok(())
}

async fn health() -> Json<HealthResponse> {
    Json(HealthResponse { status: "ok".to_string(), service: "guardian".to_string() })
}

async fn ready() -> Json<HealthResponse> {
    Json(HealthResponse { status: "ok".to_string(), service: "guardian".to_string() })
}
