//! HTTP server implementation

use anyhow::Result;
use axum::serve;
use std::net::SocketAddr;
use tokio::net::TcpListener;
use tracing::info;

use crate::{
    api::create_router,
    handlers::AppState,
};

/// Configuration for the attestation server
#[derive(Debug, Clone)]
pub struct ServerConfig {
    /// Address to bind the server to
    pub bind_address: SocketAddr,
    /// Request timeout in seconds
    pub request_timeout_seconds: u64,
    /// Maximum request body size in bytes
    pub max_request_size: usize,
}

impl Default for ServerConfig {
    fn default() -> Self {
        Self {
            bind_address: format!(
                "{}:{}",
                common::ATTESTATION_SERVICE_BIND_ADDR,
                common::ATTESTATION_SERVICE_PORT
            )
            .parse()
            .unwrap(),
            request_timeout_seconds: common::ATTESTATION_SERVICE_REQUEST_TIMEOUT_SECS,
            max_request_size: common::ATTESTATION_SERVICE_MAX_REQUEST_SIZE,
        }
    }
}

/// Main attestation server
pub struct AttestationServer {
    config: ServerConfig,
    state: AppState,
}

impl AttestationServer {
    /// Create a new attestation server
    pub async fn new(config: ServerConfig) -> Result<Self> {
        info!("Initializing attestation server");
        
        let state = AppState::new().await?;
        
        Ok(Self { config, state })
    }

    /// Start the server
    pub async fn run(self) -> Result<()> {
        info!("Starting attestation server on {}", self.config.bind_address);
        
        // Create router with middleware
        let app = create_router(self.state)
            .layer(axum::extract::DefaultBodyLimit::max(self.config.max_request_size));

        // Create TCP listener
        let listener = TcpListener::bind(&self.config.bind_address).await?;
        
        info!("Attestation server listening on {}", self.config.bind_address);
        
        // Start server with graceful shutdown
        serve(listener, app)
            .with_graceful_shutdown(shutdown_signal())
            .await?;

        info!("Attestation server stopped");
        Ok(())
    }
}

/// Wait for shutdown signal
async fn shutdown_signal() {
    let ctrl_c = async {
        tokio::signal::ctrl_c()
            .await
            .expect("failed to install Ctrl+C handler");
    };

    #[cfg(unix)]
    let terminate = async {
        tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
            .expect("failed to install signal handler")
            .recv()
            .await;
    };

    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();

    tokio::select! {
        _ = ctrl_c => {
            info!("Received Ctrl+C, shutting down");
        },
        _ = terminate => {
            info!("Received SIGTERM, shutting down");
        },
    }
}