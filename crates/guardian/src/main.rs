//! Guardian TEE-KMS service entrypoint.

use anyhow::Result;
use std::sync::Arc;
use tracing::info;

fn parse_hex_ip(hex_str: &str) -> Result<String> {
    if hex_str.len() != 8 {
        anyhow::bail!(
            "Invalid hex IP format: expected 8 characters, got {}",
            hex_str.len()
        );
    }

    let mut octets = Vec::with_capacity(4);
    for i in 0..4 {
        let start = i * 2;
        let end = start + 2;
        let byte_str = &hex_str[start..end];
        let byte = u8::from_str_radix(byte_str, 16).map_err(|e| {
            anyhow::anyhow!("Failed to parse hex byte '{}': {}", byte_str, e)
        })?;
        octets.push(byte);
    }

    Ok(format!(
        "{}.{}.{}.{}",
        octets[0], octets[1], octets[2], octets[3]
    ))
}

fn get_node_ip() -> Result<String> {
    use std::fs;

    let hex_ip = fs::read_to_string("/var/lib/dhcp/option-224")
        .map_err(|e| {
            anyhow::anyhow!(
                "Failed to read DHCP option 224 from /var/lib/dhcp/option-224: {}",
                e
            )
        })?
        .trim()
        .to_string();

    // Parse hex format to dotted-decimal IP
    let ip = parse_hex_ip(&hex_ip)?;

    // Validate it's a valid IPv4 address
    ip.parse::<std::net::Ipv4Addr>().map_err(|e| {
        anyhow::anyhow!(
            "Converted hex '{}' to invalid IPv4 address '{}': {}",
            hex_ip,
            ip,
            e
        )
    })?;

    info!("Public IP identity from DHCP option 224: {} -> {}", hex_ip, ip);
    Ok(ip)
}

#[tokio::main]
async fn main() -> Result<()> {
    let public_ip = get_node_ip()?;
    let public_ip_addr = public_ip.parse::<std::net::Ipv4Addr>()?;

    if let Err(e) = common::logging::init_logging(public_ip.clone()) {
        eprintln!("Failed to initialize logging: {}", e);
    }

    info!("Starting Guardian TEE-KMS Service");

    if !attestation::Platform::is_available() {
        tracing::warn!("TDX platform not available - attestation endpoints will not work");
    }

    info!("Public IP identity: {}", public_ip);

    // Use bootstrap crate types
    let node_id = bootstrap::ip_to_node_id(&public_ip_addr);

    let keypair = consensus::NodeKeypair::load_or_generate(common::config::NODE_KEYPAIR_PATH)?;
    let measurement_hash = if attestation::Platform::is_available() {
        consensus::NodeKeypair::compute_measurement_hash()?
    } else {
        // Fallback for non-TDX environments (testing)
        "test-measurement-hash".to_string()
    };
    info!("Node keypair loaded, measurement hash: {}", &measurement_hash[..16]);

    // Initialize the global TrustedPeerRegistry singleton ONCE at startup
    // All components access it via TrustedPeerRegistry::get()
    bootstrap::TrustedPeerRegistry::init();
    let gossip_cache = Arc::new(bootstrap::GossipedPeerCache::new());
    let ip_blacklist = Arc::new(bootstrap::IPBlacklist::new(
        std::time::Duration::from_secs(common::config::IP_BLACKLIST_DURATION_SECS)
    ));

    let bind_addr = common::config::ATTESTATION_SERVICE_BIND_ADDR;
    let api_port = common::config::ATTESTATION_SERVICE_PORT;
    let raft_port = common::config::CONSENSUS_API_PORT;
    
    info!("Starting API servers (bootstrapping mode)...");
    let api_state = guardian::ApiState::new(node_id);
    let raft_api_state = consensus::raft_api_server::RaftApiState::new();

    tokio::spawn({
        let state = api_state.clone();
        async move {
            if let Err(e) = guardian::start_api_server(state, bind_addr, api_port).await {
                tracing::error!("Guardian API server failed: {}", e);
            }
        }
    });
    
    tokio::spawn({
        let state = raft_api_state.clone();
        async move {
            if let Err(e) = consensus::start_raft_api_server(state, bind_addr, raft_port).await {
                tracing::error!("RAFT API server failed: {}", e);
            }
        }
    });

    tokio::time::sleep(tokio::time::Duration::from_millis(100)).await;
    info!("API servers started");

    let registry_url = common::config::MEASUREMENT_REGISTRY_URL;
    let namespace = "guardian";

    // Use bootstrap crate's MeasurementRegistryClient
    let registry_client = bootstrap::MeasurementRegistryClient::new(registry_url.to_string());

    info!("Validating cluster configuration...");
    let bootstrap_nodes = registry_client.get_nodes(namespace).await?;

    if bootstrap_nodes.len() < 3 {
        anyhow::bail!(
            "Minimum 3 nodes required in registry, found {}. This service requires a minimum 3-node cluster.",
            bootstrap_nodes.len()
        );
    }

    info!("Found {} nodes in registry (minimum satisfied)", bootstrap_nodes.len());

    info!("Starting peer attestation manager...");
    let peer_manager = if common::config::GOSSIP_ENABLED {
        bootstrap::PeerAttestationManager::with_gossip(
            node_id,
            registry_url.to_string(),
            namespace.to_string(),
            gossip_cache.clone(),
            ip_blacklist.clone(),
        )
    } else {
        bootstrap::PeerAttestationManager::new(
            node_id,
            registry_url.to_string(),
            namespace.to_string(),
        )
    };

    tokio::spawn(async move {
        peer_manager.run().await;
    });

    if common::config::GOSSIP_ENABLED {
        info!("Starting peer gossip manager...");
        let raft_address = format!("{}:{}", public_ip, raft_port).parse()?;
        let api_address = format!("{}:{}", public_ip, api_port).parse()?;

        let gossip_config = bootstrap::GossipConfig {
            enabled: true,
            pull_interval_secs: common::config::GOSSIP_PULL_INTERVAL_SECS,
            max_peers_per_message: common::config::GOSSIP_MAX_PEERS_PER_MESSAGE,
            max_advertisement_age_hours: common::config::GOSSIP_MAX_ADVERTISEMENT_AGE_HOURS,
        };

        let gossip_manager = bootstrap::PeerGossipManager::new(
            node_id,
            raft_address,
            api_address,
            &keypair.private_key,
            measurement_hash,
            gossip_cache.clone(),
            gossip_config,
        );

        tokio::spawn(async move {
            gossip_manager.run().await;
        });
    }

    if common::config::GOSSIP_ENABLED {
        let blacklist_cleanup = ip_blacklist.clone();
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(std::time::Duration::from_secs(3600)).await; // Every hour
                blacklist_cleanup.cleanup_expired();
            }
        });
    }

    let raft_address = format!("{}:{}", public_ip, raft_port).parse()?;
    let api_address = format!("{}:{}", bind_addr, api_port).parse()?;

    let cluster_config = consensus::types::ClusterConfig {
        node_id,
        raft_address,
        api_address,
        measurement_registry_url: registry_url.to_string(),
        measurement_namespace: namespace.to_string(),
    };

    // Create RAFT node - uses global TrustedPeerRegistry singleton
    let storage_path = std::path::PathBuf::from(common::config::RAFT_STORAGE_PATH);
    let raft_node = Arc::new(
        consensus::RaftNode::new(cluster_config, storage_path).await?
    );

    info!("Injecting RAFT node into API servers");
    api_state.set_raft_node(raft_node.clone()).await;
    raft_api_state.set_raft_node(raft_node.clone()).await;

    // Start the RaftCoordinator - handles cluster formation and membership
    info!("Starting RAFT coordinator...");
    let coordinator = consensus::RaftCoordinator::new(node_id, raft_node.clone());

    tokio::spawn(async move {
        coordinator.run().await;
    });

    info!("Guardian initialization complete - background workers running");
    info!("Waiting for peer attestation and cluster formation...");

    // Keep main thread alive forever
    loop {
        tokio::time::sleep(tokio::time::Duration::from_secs(3600)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_hex_ip_valid() {
        // Test typical VM IP: 192.168.122.20
        let result = parse_hex_ip("c0a87a14");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "192.168.122.20");

        // Test another IP: 192.168.122.21
        let result = parse_hex_ip("c0a87a15");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "192.168.122.21");

        // Test 10.0.0.1
        let result = parse_hex_ip("0a000001");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "10.0.0.1");

        // Test 255.255.255.255
        let result = parse_hex_ip("ffffffff");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "255.255.255.255");

        // Test 0.0.0.0
        let result = parse_hex_ip("00000000");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "0.0.0.0");
    }

    #[test]
    fn test_parse_hex_ip_invalid_length() {
        // Too short
        let result = parse_hex_ip("c0a87a");
        assert!(result.is_err());
        assert!(result.unwrap_err().to_string().contains("expected 8 characters"));

        // Too long
        let result = parse_hex_ip("c0a87a1400");
        assert!(result.is_err());
        assert!(result.unwrap_err().to_string().contains("expected 8 characters"));

        // Empty
        let result = parse_hex_ip("");
        assert!(result.is_err());
    }

    #[test]
    fn test_parse_hex_ip_invalid_hex() {
        // Contains non-hex characters
        let result = parse_hex_ip("c0a87azz");
        assert!(result.is_err());
        assert!(result.unwrap_err().to_string().contains("Failed to parse hex byte"));

        // Contains spaces
        let result = parse_hex_ip("c0a8 7a14");
        assert!(result.is_err());

        // Contains uppercase (should still work)
        let result = parse_hex_ip("C0A87A14");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "192.168.122.20");
    }

    #[test]
    fn test_parse_hex_ip_mixed_case() {
        // Mixed case should work
        let result = parse_hex_ip("C0a87A14");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "192.168.122.20");
    }
}
