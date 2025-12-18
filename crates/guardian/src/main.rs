//! Guardian service main entrypoint

use anyhow::Result;
use std::sync::Arc;
use tracing::info;

#[tokio::main]
async fn main() -> Result<()> {
    // TODO: Load configuration from compiled-in constants or environment
    let node_id = std::env::var("NODE_ID")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(1u64);
    let cluster_name = std::env::var("CLUSTER_NAME")
        .unwrap_or_else(|_| "guardian-cluster".to_string());
    let host = std::env::var("HOST")
        .unwrap_or_else(|_| format!("node-{}", node_id));
    
    // Initialize logging with context
    let log_context = common::logging::LogContext {
        node_id,
        cluster: cluster_name,
        host: host.clone(),
        role: Some("follower".to_string()), // Initial role, will be updated
    };
    
    if let Err(e) = common::logging::init_logging_with_context(Some(log_context)) {
        eprintln!("Failed to initialize logging: {}", e);
    }

    info!("Starting Guardian TEE-KMS Service");

    // Check TDX availability
    if !attestation::Platform::is_available() {
        tracing::warn!("TDX platform not available - attestation endpoints will not work");
    }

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
