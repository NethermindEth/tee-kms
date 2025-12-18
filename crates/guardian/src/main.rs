//! Guardian service main entrypoint

use anyhow::Result;
use std::sync::Arc;
use tracing::info;

/// Get the primary IPv4 address of this node
fn get_ipv4_address() -> Result<String> {
    use std::net::Ipv4Addr;
    use std::process::Command;
    
    // Try to get IP from eth0 interface using ip command
    let output = Command::new("ip")
        .args(&["addr", "show", "eth0"])
        .output()?;
    
    if output.status.success() {
        let output_str = String::from_utf8_lossy(&output.stdout);
        
        // Parse output for IPv4 address: look for "inet X.X.X.X/"
        for line in output_str.lines() {
            let line = line.trim();
            if line.starts_with("inet ") {
                if let Some(addr_part) = line.split_whitespace().nth(1) {
                    if let Some(addr) = addr_part.split('/').next() {
                        // Validate it's a proper IPv4 address
                        if let Ok(ip) = addr.parse::<Ipv4Addr>() {
                            return Ok(ip.to_string());
                        }
                    }
                }
            }
        }
    }
    
    // Fallback to a default if we can't detect the IP
    Ok("127.0.0.1".to_string())
}

#[tokio::main]
async fn main() -> Result<()> {
    // Use compile-time configuration
    let node_id = 1u64; // Single node for now
    let cluster_name = "guardian-cluster".to_string();
    
    // Get host IPv4 address
    let host = get_ipv4_address().unwrap_or_else(|e| {
        eprintln!("Warning: Could not detect IPv4 address: {}, using 127.0.0.1", e);
        "127.0.0.1".to_string()
    });
    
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
    info!("Node ID: {}, Host: {}", node_id, host);

    // Check TDX availability
    if !attestation::Platform::is_available() {
        tracing::warn!("TDX platform not available - attestation endpoints will not work");
    }

    // Use configuration constants
    let bind_addr = common::config::ATTESTATION_SERVICE_BIND_ADDR;
    let api_port = common::config::ATTESTATION_SERVICE_PORT;
    let raft_port = common::config::CONSENSUS_API_PORT;

    // Initialize RAFT node
    info!("Initializing RAFT consensus");
    let cluster_config = consensus::types::ClusterConfig {
        node_id,
        raft_address: format!("{}:{}", common::config::CONSENSUS_API_BIND_ADDR, raft_port).parse()?,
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
