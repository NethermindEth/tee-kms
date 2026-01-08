//! Guardian TEE-KMS service entrypoint.

use anyhow::Result;
use axum::{
    extract::State,
    http::StatusCode,
    response::{IntoResponse, Response},
    Json, Router,
};
use peer_registry::{is_tee_available, TdxQuote, Tee};
use std::sync::Arc;
use tokio::net::TcpListener;
use tower_http::trace::TraceLayer;
use tracing::info;

/// Path to instance_id file (generated at boot by init script).
const INSTANCE_ID_PATH: &str = "/run/guardian/instance_id";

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

    let node_id = bootstrap::ip_to_node_id(&public_ip_addr);
    info!("Node ID: {} (IP: {})", node_id, public_ip);

    let instance_id = load_instance_id()?;
    info!("Instance ID: {}...", &instance_id[..16]);

    let measurement_hash =
        if tee_available { compute_measurement_hash().await? } else { "0".repeat(64) };
    info!("Measurement hash: {}...", &measurement_hash[..16]);

    // Initialize global state
    bootstrap::TrustedPeerRegistry::init();
    let gossip_cache = Arc::new(bootstrap::GossipedPeerCache::new());

    // Configuration
    let bind_addr = common::config::ATTESTATION_SERVICE_BIND_ADDR;
    let api_port = common::config::ATTESTATION_SERVICE_PORT;
    let raft_port = common::config::CONSENSUS_API_PORT;
    let registry_url = common::config::MEASUREMENT_REGISTRY_URL;
    let namespace = "guardian";

    // Attestation API with event handling
    let attestation_state = bootstrap::AttestationApiState::new(registry_url.to_string());
    tokio::spawn({
        let handler = bootstrap::AttestationEventHandler::new(
            namespace.to_string(),
            attestation_state.subscribe(),
        );
        async move { handler.run().await }
    });
    tokio::spawn(bootstrap::cleanup_task(attestation_state.peer_registry.clone()));

    // API state
    let api_state = guardian::ApiState::new(node_id);
    let guardian_node_state = bootstrap::GuardianNodeApiState::new(
        node_id,
        attestation_state,
        gossip_cache.clone(),
        bootstrap::GossipConfig::default(),
    );

    // Start RAFT API server
    let raft_api_state = consensus::raft_api_server::RaftApiState::new();
    tokio::spawn({
        let state = raft_api_state.clone();
        async move {
            if let Err(e) = consensus::start_raft_api_server(state, bind_addr, raft_port).await {
                tracing::error!("RAFT API server failed: {}", e);
            }
        }
    });

    // Start combined Guardian API server
    tokio::spawn({
        let api_state = api_state.clone();
        let guardian_node_state = guardian_node_state.clone();
        async move {
            if let Err(e) =
                start_api_server(api_state, guardian_node_state, bind_addr, api_port).await
            {
                tracing::error!("API server failed: {}", e);
            }
        }
    });

    tokio::time::sleep(tokio::time::Duration::from_millis(100)).await;
    info!("API servers started");

    // Validate cluster configuration
    let registry_client = bootstrap::MeasurementRegistryClient::new(registry_url.to_string());
    let bootstrap_nodes = registry_client.get_nodes(namespace).await?;
    if bootstrap_nodes.len() < 3 {
        anyhow::bail!("Minimum 3 nodes required in registry, found {}", bootstrap_nodes.len());
    }
    info!("Found {} nodes in registry", bootstrap_nodes.len());

    // Network addresses
    let raft_address = format!("{}:{}", public_ip, raft_port).parse()?;
    let api_address = format!("{}:{}", public_ip, api_port).parse()?;

    // Start gossip manager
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

    let gossip_manager = bootstrap::PeerGossipManager::new(
        node_id,
        raft_address,
        api_address,
        measurement_hash,
        instance_id,
        gossip_evidence,
        gossip_cache,
        bootstrap::GossipConfig::default(),
        registry_url.to_string(),
        namespace.to_string(),
    );

    info!("Sending initial advertisement to registry nodes...");
    gossip_manager.initial_advertise().await;

    tokio::spawn(async move { gossip_manager.run().await });

    // Create RAFT node
    let cluster_config = consensus::types::ClusterConfig {
        node_id,
        raft_address,
        api_address: format!("{}:{}", bind_addr, api_port).parse()?,
        measurement_registry_url: registry_url.to_string(),
        measurement_namespace: namespace.to_string(),
    };

    let storage_path = std::path::PathBuf::from(common::config::RAFT_STORAGE_PATH);
    let raft_node = Arc::new(consensus::RaftNode::new(cluster_config, storage_path).await?);

    api_state.set_raft_node(raft_node.clone()).await;
    raft_api_state.set_raft_node(raft_node.clone()).await;

    // Start RAFT coordinator
    let coordinator = consensus::RaftCoordinator::new(node_id, raft_node);
    tokio::spawn(async move { coordinator.run().await });

    info!("Guardian initialization complete");
    info!("Waiting for peer attestation and cluster formation...");

    std::future::pending::<()>().await;
    Ok(())
}

// =============================================================================
// Helper Functions
// =============================================================================

/// Load instance_id from tmpfs (generated at boot by init script).
fn load_instance_id() -> Result<String> {
    let instance_id = std::fs::read_to_string(INSTANCE_ID_PATH)
        .map_err(|e| {
            anyhow::anyhow!("Failed to read instance_id from {}: {}", INSTANCE_ID_PATH, e)
        })?
        .trim()
        .to_string();

    if instance_id.len() != 64 {
        anyhow::bail!("Invalid instance_id length: {} (expected 64)", instance_id.len());
    }
    hex::decode(&instance_id).map_err(|e| anyhow::anyhow!("Invalid instance_id hex: {}", e))?;

    Ok(instance_id)
}

/// Compute measurement hash from live TDX attestation.
async fn compute_measurement_hash() -> Result<String> {
    use attester::{tdx::TdxAttester, Attester};

    let evidence = TdxAttester::default()
        .get_evidence(vec![0u8; 64])
        .await
        .map_err(|e| anyhow::anyhow!("Failed to generate TDX evidence: {}", e))?;

    // Use peer_registry's TdxQuote for parsing (single source of truth)
    let quote = TdxQuote::from_json(evidence)
        .map_err(|e| anyhow::anyhow!("Failed to parse TDX quote: {}", e))?;

    Ok(quote.measurement_hash())
}

/// Get node IP from DHCP option 224.
fn get_node_ip() -> Result<String> {
    let hex_ip = std::fs::read_to_string("/var/lib/dhcp/option-224")
        .map_err(|e| anyhow::anyhow!("Failed to read DHCP option 224: {}", e))?
        .trim()
        .to_string();

    if hex_ip.len() != 8 {
        anyhow::bail!("Invalid hex IP format: expected 8 characters, got {}", hex_ip.len());
    }

    let octets: Result<Vec<u8>, _> =
        (0..4).map(|i| u8::from_str_radix(&hex_ip[i * 2..i * 2 + 2], 16)).collect();
    let octets = octets.map_err(|e| anyhow::anyhow!("Failed to parse hex IP: {}", e))?;

    let ip = format!("{}.{}.{}.{}", octets[0], octets[1], octets[2], octets[3]);
    ip.parse::<std::net::Ipv4Addr>()
        .map_err(|e| anyhow::anyhow!("Invalid IPv4 address '{}': {}", ip, e))?;

    info!("Public IP from DHCP option 224: {} -> {}", hex_ip, ip);
    Ok(ip)
}

// =============================================================================
// API Server
// =============================================================================

async fn start_api_server(
    api_state: guardian::ApiState,
    guardian_node_state: bootstrap::GuardianNodeApiState,
    bind_addr: &str,
    port: u16,
) -> anyhow::Result<()> {
    // Initialize metrics (ignore errors if already initialized)
    let _ = common::metrics::init_metrics();
    let _ = consensus::metrics::init_raft_metrics();

    let guardian_router = Router::new()
        .route("/metrics", axum::routing::get(metrics_handler))
        .route("/health", axum::routing::get(health_handler))
        .route("/logging/set-context", axum::routing::post(set_log_context_handler))
        .with_state(api_state);

    let app = guardian_router
        .merge(bootstrap::create_guardian_node_router(guardian_node_state))
        .layer(TraceLayer::new_for_http());

    let addr: std::net::SocketAddr = format!("{}:{}", bind_addr, port).parse()?;
    info!("Starting API server on {}", addr);

    let listener = TcpListener::bind(addr).await?;
    axum::serve(listener, app.into_make_service()).await?;

    Ok(())
}

async fn metrics_handler() -> Response {
    let metrics = common::metrics::gather_metrics();
    (StatusCode::OK, [("content-type", "text/plain; version=0.0.4")], metrics).into_response()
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
    common::logging::set_log_context(req.key.clone(), req.value)
        .map_err(|_| StatusCode::BAD_REQUEST)?;

    Ok(Json(guardian::api_server::SetLogContextResponse {
        status: "ok".to_string(),
        context: common::logging::get_log_context(),
    }))
}

// =============================================================================
// Tests
// =============================================================================

#[cfg(test)]
mod tests {
    #[test]
    fn test_get_node_ip_parsing() {
        // Test the hex parsing logic directly since get_node_ip reads from filesystem
        let hex_ip = "c0a87a14";
        let octets: Result<Vec<u8>, _> =
            (0..4).map(|i| u8::from_str_radix(&hex_ip[i * 2..i * 2 + 2], 16)).collect();
        let octets = octets.unwrap();
        let ip = format!("{}.{}.{}.{}", octets[0], octets[1], octets[2], octets[3]);
        assert_eq!(ip, "192.168.122.20");
    }
}
