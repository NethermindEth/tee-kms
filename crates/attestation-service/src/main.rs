//! TDX Attestation Service
//!
//! A secure, minimal-surface-area REST API service for TDX attestation operations.

use anyhow::Result;
use clap::Parser;
use std::net::SocketAddr;
use tracing::{info, Level};

use attestation_service::{AttestationServer, server::ServerConfig};

#[derive(Parser)]
#[command(name = "attestation-service")]
#[command(about = "Secure TDX attestation API service")]
#[command(version)]
struct Cli {
    /// Address to bind the server to
    #[arg(short, long, default_value = "0.0.0.0:8443")]
    bind: SocketAddr,

    /// Request timeout in seconds
    #[arg(short, long, default_value = "30")]
    timeout: u64,

    /// Maximum request body size in bytes
    #[arg(short, long, default_value = "1048576")] // 1MB
    max_size: usize,

    /// Enable verbose logging
    #[arg(short, long)]
    verbose: bool,

    /// Enable debug logging
    #[arg(short, long)]
    debug: bool,
}

#[tokio::main]
async fn main() -> Result<()> {
    let cli = Cli::parse();

    // Initialize logging
    let log_level = if cli.debug {
        Level::DEBUG
    } else if cli.verbose {
        Level::INFO
    } else {
        Level::WARN
    };

    tracing_subscriber::fmt()
        .with_max_level(log_level)
        .with_target(false)
        .with_thread_ids(false)
        .with_file(false)
        .with_line_number(false)
        .init();

    info!("Starting TEE-KMS Attestation Service v{}", env!("CARGO_PKG_VERSION"));

    // Create server configuration
    let config = ServerConfig {
        bind_address: cli.bind,
        request_timeout_seconds: cli.timeout,
        max_request_size: cli.max_size,
    };

    // Create and start server
    let server = AttestationServer::new(config).await?;
    server.run().await?;

    Ok(())
}