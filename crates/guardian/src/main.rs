//! Guardian TEE-KMS service entrypoint.

use anyhow::Result;
use peer_registry::{is_tee_available, Tee};
use sha2::{Digest, Sha256};
use std::sync::Arc;
use tracing::info;

/// Path to instance_id file (generated at boot by init script).
const INSTANCE_ID_PATH: &str = "/run/guardian/instance_id";

/// Load instance_id from tmpfs.
///
/// The instance_id is generated at boot by the guardian-init service and
/// written to tmpfs. This ensures:
/// - Fresh random ID on each boot (not persisted across reboots)
/// - Written before guardian starts (systemd dependency)
/// - Lives in memory-only filesystem (no disk persistence)
fn load_instance_id() -> Result<String> {
    let instance_id = std::fs::read_to_string(INSTANCE_ID_PATH).map_err(|e| {
        anyhow::anyhow!(
            "Failed to read instance_id from {}: {}. \
             Ensure guardian-init.service ran before guardian.service.",
            INSTANCE_ID_PATH,
            e
        )
    })?;

    let instance_id = instance_id.trim().to_string();

    // Validate format: 64 hex chars (32 bytes)
    if instance_id.len() != 64 {
        anyhow::bail!("Invalid instance_id length: {} (expected 64 hex chars)", instance_id.len());
    }

    hex::decode(&instance_id).map_err(|e| anyhow::anyhow!("Invalid instance_id hex: {}", e))?;

    Ok(instance_id)
}

/// Compute measurement hash from live TDX attestation.
///
/// Generates a fresh TDX quote and computes SHA256(RTMR0 || RTMR1 || RTMR2 || RTMR3).
async fn compute_measurement_hash() -> Result<String> {
    use attester::{tdx::TdxAttester, Attester};
    use base64::Engine;

    let attester = TdxAttester::default();
    let evidence = attester
        .get_evidence(vec![0u8; 64])
        .await
        .map_err(|e| anyhow::anyhow!("Failed to generate TDX evidence: {}", e))?;

    // Extract quote from evidence JSON
    let quote_b64 = evidence["quote"]
        .as_str()
        .ok_or_else(|| anyhow::anyhow!("Missing quote field in evidence"))?;
    let quote = base64::prelude::BASE64_STANDARD
        .decode(quote_b64)
        .map_err(|e| anyhow::anyhow!("Failed to decode quote: {}", e))?;

    // Parse RTMRs from quote (same logic as backend/tdx.rs)
    let version = u16::from_le_bytes([quote[0], quote[1]]);
    let body_offset = match version {
        4 => 48,
        5 => 48 + 2 + 4,
        _ => anyhow::bail!("Unsupported quote version: {}", version),
    };

    const RTMR_OFFSET: usize = 328;
    const RTMR_SIZE: usize = 48;

    let rtmr0_start = body_offset + RTMR_OFFSET;
    if quote.len() < rtmr0_start + 4 * RTMR_SIZE {
        anyhow::bail!("Quote too short to contain RTMRs");
    }

    let mut hasher = Sha256::new();
    for i in 0..4 {
        let start = rtmr0_start + i * RTMR_SIZE;
        hasher.update(&quote[start..start + RTMR_SIZE]);
    }

    Ok(hex::encode(hasher.finalize()))
}

fn parse_hex_ip(hex_str: &str) -> Result<String> {
    if hex_str.len() != 8 {
        anyhow::bail!("Invalid hex IP format: expected 8 characters, got {}", hex_str.len());
    }

    let mut octets = Vec::with_capacity(4);
    for i in 0..4 {
        let start = i * 2;
        let end = start + 2;
        let byte_str = &hex_str[start..end];
        let byte = u8::from_str_radix(byte_str, 16)
            .map_err(|e| anyhow::anyhow!("Failed to parse hex byte '{}': {}", byte_str, e))?;
        octets.push(byte);
    }

    Ok(format!("{}.{}.{}.{}", octets[0], octets[1], octets[2], octets[3]))
}

fn get_node_ip() -> Result<String> {
    use std::fs;

    let hex_ip = fs::read_to_string("/var/lib/dhcp/option-224")
        .map_err(|e| {
            anyhow::anyhow!("Failed to read DHCP option 224 from /var/lib/dhcp/option-224: {}", e)
        })?
        .trim()
        .to_string();

    let ip = parse_hex_ip(&hex_ip)?;

    ip.parse::<std::net::Ipv4Addr>().map_err(|e| {
        anyhow::anyhow!("Converted hex '{}' to invalid IPv4 address '{}': {}", hex_ip, ip, e)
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

    let tee_available = is_tee_available(Tee::Tdx);
    if !tee_available {
        tracing::warn!("TDX platform not available - attestation endpoints will not work");
    }

    info!("Public IP identity: {}", public_ip);

    // Use bootstrap crate types
    let node_id = bootstrap::ip_to_node_id(&public_ip_addr);

    // Load instance_id from tmpfs (generated at boot by init script)
    let instance_id = load_instance_id()?;
    info!("Instance ID: {}...", &instance_id[..16]);

    // Compute measurement hash from live attestation
    let measurement_hash = if tee_available {
        compute_measurement_hash().await?
    } else {
        "0".repeat(64) // Test placeholder
    };
    info!("Measurement hash: {}...", &measurement_hash[..16]);

    // Initialize the global TrustedPeerRegistry singleton ONCE at startup
    bootstrap::TrustedPeerRegistry::init();

    let gossip_cache = Arc::new(bootstrap::GossipedPeerCache::new());

    let bind_addr = common::config::ATTESTATION_SERVICE_BIND_ADDR;
    let api_port = common::config::ATTESTATION_SERVICE_PORT;
    let raft_port = common::config::CONSENSUS_API_PORT;

    let registry_url = common::config::MEASUREMENT_REGISTRY_URL;
    let namespace = "guardian";

    // Create attestation API state (new two-phase protocol)
    let attestation_state = bootstrap::AttestationApiState::new(registry_url.to_string());

    // Subscribe to PeerRegistry events and start event handler
    let events = attestation_state.subscribe();
    let event_handler = bootstrap::AttestationEventHandler::new(namespace.to_string(), events);
    tokio::spawn(async move {
        event_handler.run().await;
    });

    // Start cleanup task for expired pending challenges
    tokio::spawn(bootstrap::cleanup_task(attestation_state.peer_registry.clone()));

    // Gossip configuration
    let gossip_config = bootstrap::GossipConfig {
        enabled: common::config::GOSSIP_ENABLED,
        pull_interval_secs: common::config::GOSSIP_PULL_INTERVAL_SECS,
        max_peers_per_message: common::config::GOSSIP_MAX_PEERS_PER_MESSAGE,
        max_advertisement_age_hours: common::config::GOSSIP_MAX_ADVERTISEMENT_AGE_HOURS,
    };

    // Create Guardian Node API state
    let guardian_node_api_state = bootstrap::GuardianNodeApiState::new(
        node_id,
        attestation_state.clone(),
        gossip_cache.clone(),
        gossip_config.clone(),
    );

    info!("Starting API servers (bootstrapping mode)...");

    // Start Guardian API server (metrics, health, logging)
    let api_state = guardian::ApiState::new(node_id);

    // Start RAFT API server (raft-append, raft-vote, raft-snapshot)
    let raft_api_state = consensus::raft_api_server::RaftApiState::new();
    tokio::spawn({
        let state = raft_api_state.clone();
        async move {
            if let Err(e) = consensus::start_raft_api_server(state, bind_addr, raft_port).await {
                tracing::error!("RAFT API server failed: {}", e);
            }
        }
    });

    // Start combined Guardian + Guardian Node API server on port 8443
    tokio::spawn({
        let api_state = api_state.clone();
        let guardian_node_state = guardian_node_api_state.clone();
        async move {
            if let Err(e) =
                start_combined_api_server(api_state, guardian_node_state, bind_addr, api_port).await
            {
                tracing::error!("Combined API server failed: {}", e);
            }
        }
    });

    tokio::time::sleep(tokio::time::Duration::from_millis(100)).await;
    info!("API servers started");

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

    // Create addresses for gossip manager
    let raft_address = format!("{}:{}", public_ip, raft_port).parse()?;
    let api_address = format!("{}:{}", public_ip, api_port).parse()?;

    // Generate TEE evidence for gossip advertisements
    // This binds our addresses to our TEE instance via REPORTDATA
    let gossip_evidence = if tee_available {
        bootstrap::generate_gossip_evidence(&raft_address, &api_address, &instance_id)
            .await
            .unwrap_or_else(|e| {
                tracing::warn!("Failed to generate gossip evidence: {}", e);
                String::new()
            })
    } else {
        String::new()
    };

    // Create gossip manager
    let gossip_manager = if common::config::GOSSIP_ENABLED {
        Some(bootstrap::PeerGossipManager::new(
            node_id,
            raft_address,
            api_address,
            measurement_hash,
            instance_id,
            gossip_evidence,
            gossip_cache.clone(),
            gossip_config,
            registry_url.to_string(),
            namespace.to_string(),
        ))
    } else {
        None
    };

    // Send initial advertisement to all registry nodes
    if let Some(ref gm) = gossip_manager {
        info!("Sending initial advertisement to registry nodes...");
        gm.initial_advertise().await;
    }

    // Start gossip manager background loop (periodic peer list pulls)
    if let Some(gm) = gossip_manager {
        info!("Starting peer gossip manager...");
        tokio::spawn(async move {
            gm.run().await;
        });
    }

    let cluster_config = consensus::types::ClusterConfig {
        node_id,
        raft_address,
        api_address: format!("{}:{}", bind_addr, api_port).parse()?,
        measurement_registry_url: registry_url.to_string(),
        measurement_namespace: namespace.to_string(),
    };

    // Create RAFT node - uses global TrustedPeerRegistry singleton
    let storage_path = std::path::PathBuf::from(common::config::RAFT_STORAGE_PATH);
    let raft_node = Arc::new(consensus::RaftNode::new(cluster_config, storage_path).await?);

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

/// Start combined API server with both Guardian API and Guardian Node API routes.
async fn start_combined_api_server(
    api_state: guardian::ApiState,
    guardian_node_state: bootstrap::GuardianNodeApiState,
    bind_addr: &str,
    port: u16,
) -> anyhow::Result<()> {
    use axum::Router;
    use std::net::SocketAddr;
    use tokio::net::TcpListener;
    use tower_http::trace::TraceLayer;

    let addr: SocketAddr = format!("{}:{}", bind_addr, port).parse()?;

    // Initialize metrics
    if let Err(e) = common::metrics::init_metrics() {
        tracing::warn!("Failed to initialize base metrics (may already be initialized): {}", e);
    }
    if let Err(e) = consensus::metrics::init_raft_metrics() {
        tracing::warn!("Failed to initialize RAFT metrics (may already be initialized): {}", e);
    }

    // Create Guardian API router (metrics, health, logging)
    let guardian_router = Router::new()
        .route("/metrics", axum::routing::get(metrics_handler))
        .route("/health", axum::routing::get(health_handler))
        .route("/logging/set-context", axum::routing::post(set_log_context_handler))
        .with_state(api_state);

    // Create Guardian Node API router (attestation, peers, advertise)
    let guardian_node_router = bootstrap::create_guardian_node_router(guardian_node_state);

    // Merge routers
    let app = guardian_router.merge(guardian_node_router).layer(TraceLayer::new_for_http());

    info!("Starting combined API server on {}", addr);

    let listener = TcpListener::bind(addr).await?;
    axum::serve(listener, app.into_make_service()).await?;

    Ok(())
}

// Handler functions for the combined server
use axum::{
    extract::State,
    http::StatusCode,
    response::{IntoResponse, Response},
    Json,
};

async fn metrics_handler() -> Response {
    let metrics_text = common::metrics::gather_metrics();
    (StatusCode::OK, [("content-type", "text/plain; version=0.0.4")], metrics_text).into_response()
}

async fn health_handler(
    State(state): State<guardian::ApiState>,
) -> Result<Json<common::HealthResponse>, StatusCode> {
    let trusted_peers = bootstrap::TrustedPeerRegistry::get().get_trusted_nodes().await;

    let raft_node_guard = state.raft_node.read().await;

    let (status, term, cluster_size) = match &*raft_node_guard {
        Some(raft_node) => {
            let node_state =
                raft_node.get_node_state().await.map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)?;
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

async fn set_log_context_handler(
    Json(req): Json<guardian::api_server::SetLogContextRequest>,
) -> Result<Json<guardian::api_server::SetLogContextResponse>, StatusCode> {
    if let Err(_) = common::logging::set_log_context(req.key.clone(), req.value) {
        return Err(StatusCode::BAD_REQUEST);
    }

    let context = common::logging::get_log_context();

    Ok(Json(guardian::api_server::SetLogContextResponse { status: "ok".to_string(), context }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_hex_ip_valid() {
        let result = parse_hex_ip("c0a87a14");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "192.168.122.20");

        let result = parse_hex_ip("c0a87a15");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "192.168.122.21");

        let result = parse_hex_ip("0a000001");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "10.0.0.1");

        let result = parse_hex_ip("ffffffff");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "255.255.255.255");

        let result = parse_hex_ip("00000000");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "0.0.0.0");
    }

    #[test]
    fn test_parse_hex_ip_invalid_length() {
        let result = parse_hex_ip("c0a87a");
        assert!(result.is_err());
        assert!(result.unwrap_err().to_string().contains("expected 8 characters"));

        let result = parse_hex_ip("c0a87a1400");
        assert!(result.is_err());
        assert!(result.unwrap_err().to_string().contains("expected 8 characters"));

        let result = parse_hex_ip("");
        assert!(result.is_err());
    }

    #[test]
    fn test_parse_hex_ip_invalid_hex() {
        let result = parse_hex_ip("c0a87azz");
        assert!(result.is_err());
        assert!(result.unwrap_err().to_string().contains("Failed to parse hex byte"));

        let result = parse_hex_ip("c0a8 7a14");
        assert!(result.is_err());

        let result = parse_hex_ip("C0A87A14");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "192.168.122.20");
    }

    #[test]
    fn test_parse_hex_ip_mixed_case() {
        let result = parse_hex_ip("C0a87A14");
        assert!(result.is_ok());
        assert_eq!(result.unwrap(), "192.168.122.20");
    }
}
