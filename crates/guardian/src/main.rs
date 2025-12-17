//! Guardian service main entrypoint

use anyhow::Result;
use std::sync::Arc;
use tracing::info;

#[tokio::main]
async fn main() -> Result<()> {
    // Initialize logging
    if let Err(e) = common::logging::init_logging() {
        eprintln!("Failed to initialize logging: {}", e);
    }

    info!("Starting Guardian TEE-KMS Service");

    // Check TDX availability
    if !attestation::Platform::is_available() {
        tracing::warn!("TDX platform not available - attestation endpoints will not work");
    }

    // TODO: Load configuration from compiled-in constants
    let node_id = 1;
    let bind_addr = "0.0.0.0";
    let api_port = 8443;

    // Initialize RAFT node
    info!("Initializing RAFT consensus");
    let cluster_config = consensus::types::ClusterConfig {
        node_id,
        raft_address: format!("0.0.0.0:{}", 8444).parse()?,
        api_address: format!("{}:{}", bind_addr, api_port).parse()?,
        seed_nodes: std::collections::BTreeMap::new(),
        measurement_registry_url: common::config::MEASUREMENT_REGISTRY_URL.to_string(),
        measurement_namespace: "guardian".to_string(),
    };
    
    let raft_node = Arc::new(consensus::RaftNode::new(cluster_config).await?);

    // Start API server
    info!("Starting API server on {}:{}", bind_addr, api_port);
    guardian::start_api_server(
        raft_node,
        bind_addr,
        api_port,
    )
    .await?;

    Ok(())
}
