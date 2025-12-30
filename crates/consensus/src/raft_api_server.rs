//! RAFT HTTP API server (port 8444).

use axum::{
    extract::{ConnectInfo, Json, State},
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::{get, post},
    Router,
};
use openraft::raft::{
    AppendEntriesRequest, AppendEntriesResponse, InstallSnapshotRequest,
    InstallSnapshotResponse, VoteRequest, VoteResponse,
};
use serde::{Deserialize, Serialize};
use std::net::SocketAddr;
use std::sync::Arc;
use tokio::net::TcpListener;
use tower_http::trace::TraceLayer;
use tracing::info;

use crate::ip_blacklist::IPBlacklist;
use crate::peer_cache::PeerMetadataCache;
use common::Bytes32;
use crate::peer_gossip::{AdvertiseResponse, GossipedPeerCache, PeerAdvertisement, PeerListResponse};
use crate::trusted_peers::TrustedPeerRegistry;
use crate::types::{JoinRequest, NonceRequest, TypeConfig};
use crate::RaftNode;

#[derive(Clone)]
pub struct RaftApiState {
    pub raft_node: Arc<tokio::sync::RwLock<Option<Arc<RaftNode>>>>,
    pub gossip_cache: Option<Arc<GossipedPeerCache>>,
    pub ip_blacklist: Option<Arc<IPBlacklist>>,
    pub peer_cache: Option<Arc<PeerMetadataCache>>,
    pub trusted_peers: Option<Arc<TrustedPeerRegistry>>,
}

impl RaftApiState {
    pub fn new() -> Self {
        Self {
            raft_node: Arc::new(tokio::sync::RwLock::new(None)),
            gossip_cache: None,
            ip_blacklist: None,
            peer_cache: None,
            trusted_peers: None,
        }
    }

    pub fn with_gossip(
        gossip_cache: Arc<GossipedPeerCache>,
        ip_blacklist: Arc<IPBlacklist>,
    ) -> Self {
        Self {
            raft_node: Arc::new(tokio::sync::RwLock::new(None)),
            gossip_cache: Some(gossip_cache),
            ip_blacklist: Some(ip_blacklist),
            peer_cache: None,
            trusted_peers: None,
        }
    }

    pub fn with_full_support(
        gossip_cache: Arc<GossipedPeerCache>,
        ip_blacklist: Arc<IPBlacklist>,
        peer_cache: Arc<PeerMetadataCache>,
        trusted_peers: Arc<TrustedPeerRegistry>,
    ) -> Self {
        Self {
            raft_node: Arc::new(tokio::sync::RwLock::new(None)),
            gossip_cache: Some(gossip_cache),
            ip_blacklist: Some(ip_blacklist),
            peer_cache: Some(peer_cache),
            trusted_peers: Some(trusted_peers),
        }
    }

    pub async fn set_raft_node(&self, raft_node: Arc<RaftNode>) {
        *self.raft_node.write().await = Some(raft_node);
    }
}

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
        // Cluster management endpoints
        .route("/raft/nonce", post(nonce_handler))
        .route("/raft/join", post(join_handler))
        // Gossip protocol endpoints
        .route("/raft/advertise", post(advertise_handler))
        .route("/raft/peers", get(peers_handler))
        // Revocation/revalidation endpoints
        .route("/raft/revalidate-peers", post(revalidate_peers_handler))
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

async fn nonce_handler(
    State(state): State<RaftApiState>,
    Json(req): Json<NonceRequest>,
) -> Result<Json<crate::types::NonceResponse>, RaftApiError> {
    let raft_node = require_raft!(state);
    
    let nonce_response = raft_node
        .generate_join_nonce(req.node_id)
        .await
        .map_err(|e| RaftApiError::Internal(format!("Failed to generate nonce: {}", e)))?;

    Ok(Json(nonce_response))
}

/// Handle join request
async fn join_handler(
    State(state): State<RaftApiState>,
    Json(req): Json<JoinRequest>,
) -> Result<Json<JoinResponse>, RaftApiError> {
    let raft_node = require_raft!(state);
    
    raft_node
        .handle_join_request(req)
        .await
        .map_err(|e| RaftApiError::Internal(format!("Join request failed: {}", e)))?;

    Ok(Json(JoinResponse {
        success: true,
        message: "Node successfully joined cluster".to_string(),
    }))
}

/// Join response
#[derive(Debug, Serialize, Deserialize)]
pub struct JoinResponse {
    /// Whether join was successful
    pub success: bool,
    /// Status message
    pub message: String,
}

/// Handle peer advertisement
async fn advertise_handler(
    State(state): State<RaftApiState>,
    ConnectInfo(addr): ConnectInfo<SocketAddr>,
    Json(ad): Json<PeerAdvertisement>,
) -> Result<Json<AdvertiseResponse>, RaftApiError> {
    // Check if gossip is enabled
    let (gossip_cache, ip_blacklist) = match (&state.gossip_cache, &state.ip_blacklist) {
        (Some(cache), Some(blacklist)) => (cache, blacklist),
        _ => {
            return Ok(Json(AdvertiseResponse {
                accepted: false,
                reason: Some("Gossip not enabled".to_string()),
            }));
        }
    };

    // Check IP blacklist
    if ip_blacklist.is_blacklisted(addr.ip()).await {
        return Err(RaftApiError::Forbidden("IP blacklisted".to_string()));
    }

    // Verify signature
    match ad.verify_signature() {
        Ok(true) => {} // Valid
        Ok(false) => {
            crate::metrics::GOSSIP_ADVERTISEMENTS_REJECTED
                .with_label_values(&["invalid_signature"])
                .inc();
            return Ok(Json(AdvertiseResponse {
                accepted: false,
                reason: Some("Invalid signature".to_string()),
            }));
        }
        Err(e) => {
            crate::metrics::GOSSIP_ADVERTISEMENTS_REJECTED
                .with_label_values(&["signature_error"])
                .inc();
            return Err(RaftApiError::BadRequest(format!("Signature error: {}", e)));
        }
    }

    // Add to cache
    crate::metrics::GOSSIP_ADVERTISEMENTS_RECEIVED.inc();
    gossip_cache.add(ad).await;

    Ok(Json(AdvertiseResponse {
        accepted: true,
        reason: None,
    }))
}

/// Handle peer list request
async fn peers_handler(
    State(state): State<RaftApiState>,
    ConnectInfo(addr): ConnectInfo<SocketAddr>,
) -> Result<Json<PeerListResponse>, RaftApiError> {
    // Check if gossip is enabled
    let (gossip_cache, ip_blacklist) = match (&state.gossip_cache, &state.ip_blacklist) {
        (Some(cache), Some(blacklist)) => (cache, blacklist),
        _ => {
            return Err(RaftApiError::BadRequest("Gossip not enabled".to_string()));
        }
    };

    // Check IP blacklist
    if ip_blacklist.is_blacklisted(addr.ip()).await {
        return Err(RaftApiError::Forbidden("IP blacklisted".to_string()));
    }

    // Get all peers from cache
    crate::metrics::GOSSIP_PEER_LIST_REQUESTS.inc();
    let peers = gossip_cache.get_all_advertisements().await;

    Ok(Json(PeerListResponse { peers }))
}

// ============================================================================
// Revalidation Endpoint
// ============================================================================

/// Request to revalidate peers (triggered by revocation notification)
#[derive(Debug, Serialize, Deserialize)]
pub struct RevalidatePeersRequest {
    /// List of measurement IDs that have been revoked (hex-encoded)
    pub revoked_measurement_ids: Vec<String>,
    /// Reason for revocation
    pub reason: String,
}

/// Response from revalidate-peers endpoint
#[derive(Debug, Serialize, Deserialize)]
pub struct RevalidatePeersResponse {
    /// Number of peers that were revoked
    pub revoked_count: usize,
    /// List of IPs that were affected
    pub affected_ips: Vec<String>,
    /// Status message
    pub message: String,
}

/// Handle peer revalidation request
///
/// This endpoint is called by other nodes (or the measurement registry scanner)
/// to notify this node that certain measurements have been revoked. The node
/// will revoke trust for any peers with matching measurement IDs.
async fn revalidate_peers_handler(
    State(state): State<RaftApiState>,
    ConnectInfo(addr): ConnectInfo<SocketAddr>,
    Json(req): Json<RevalidatePeersRequest>,
) -> Result<Json<RevalidatePeersResponse>, RaftApiError> {
    // Check IP blacklist if enabled
    if let Some(ref blacklist) = state.ip_blacklist {
        if blacklist.is_blacklisted(addr.ip()).await {
            return Err(RaftApiError::Forbidden("IP blacklisted".to_string()));
        }
    }

    // Require peer_cache and trusted_peers to be configured
    let (peer_cache, trusted_peers) = match (&state.peer_cache, &state.trusted_peers) {
        (Some(cache), Some(peers)) => (cache, peers),
        _ => {
            return Err(RaftApiError::BadRequest(
                "Peer cache not configured".to_string(),
            ));
        }
    };

    tracing::info!(
        from_ip = %addr.ip(),
        revoked_count = req.revoked_measurement_ids.len(),
        reason = %req.reason,
        "Received revalidate-peers request"
    );

    let mut revoked_count = 0;
    let mut affected_ips = Vec::new();

    for measurement_id_hex in &req.revoked_measurement_ids {
        // Parse hex measurement ID
        let measurement_id = match hex::decode(measurement_id_hex) {
            Ok(bytes) if bytes.len() == 32 => Bytes32::from_slice(&bytes),
            Ok(bytes) => {
                tracing::warn!(
                    measurement_id = %measurement_id_hex,
                    len = bytes.len(),
                    "Invalid measurement ID length, skipping"
                );
                continue;
            }
            Err(e) => {
                tracing::warn!(
                    measurement_id = %measurement_id_hex,
                    error = %e,
                    "Failed to decode measurement ID, skipping"
                );
                continue;
            }
        };

        // Find all peers with this measurement_id (multiple VMs can share same software)
        let peers = peer_cache.get_by_measurement_id(&measurement_id).await;
        for peer in peers {
            let ip = peer.ip_address;

            // Revoke in peer cache
            peer_cache.revoke_peer(&peer.node_key, &req.reason).await;

            // Convert IP to node_id and revoke trust
            if let std::net::IpAddr::V4(ipv4) = ip {
                let node_id = ip_to_node_id(&ipv4);
                trusted_peers.revoke_trust(node_id).await;
            }

            affected_ips.push(ip.to_string());
            revoked_count += 1;

            tracing::warn!(
                measurement_id = %measurement_id_hex,
                ip = %ip,
                reason = %req.reason,
                "Revoked peer due to revalidation request"
            );
        }
    }

    Ok(Json(RevalidatePeersResponse {
        revoked_count,
        affected_ips,
        message: format!(
            "Processed {} revocation(s), {} peer(s) affected",
            req.revoked_measurement_ids.len(),
            revoked_count
        ),
    }))
}

/// Helper to convert IP to node_id
fn ip_to_node_id(ip: &std::net::Ipv4Addr) -> u64 {
    ip.octets()
        .into_iter()
        .fold(0, |acc, octet| acc << 8 | octet as u64)
}

/// RAFT API error type
#[derive(Debug)]
pub enum RaftApiError {
    /// Bad request
    BadRequest(String),
    /// Internal server error
    Internal(String),
    /// Node is bootstrapping
    Bootstrapping,
    /// Forbidden (e.g., IP blacklisted)
    Forbidden(String),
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
            RaftApiError::Forbidden(msg) => {
                tracing::warn!("Forbidden: {}", msg);
                (StatusCode::FORBIDDEN, msg)
            }
        };

        let body = serde_json::json!({
            "error": message
        });

        (status, Json(body)).into_response()
    }
}
