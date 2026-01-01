//! RAFT HTTP API server (port 8444).
//!
//! Provides endpoints for:
//! - OpenRaft RPC (append_entries, vote, install_snapshot)
//! - Peer gossip protocol (advertise, peers)
//! - Peer revalidation (for revocation notifications)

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
use crate::types::TypeConfig;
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

/// Expose router for testing
#[cfg(test)]
pub fn test_router(state: RaftApiState) -> Router {
    create_router(state)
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

#[cfg(test)]
mod tests {
    use super::*;
    use axum::body::Body;
    use axum::http::{Request, StatusCode};
    use std::time::Duration;
    use tower::ServiceExt;

    /// Helper to create IPBlacklist with default 24h duration
    fn test_blacklist() -> IPBlacklist {
        IPBlacklist::new(Duration::from_secs(24 * 3600))
    }

    /// Helper to create PeerMetadataCache with temp path
    fn test_peer_cache() -> PeerMetadataCache {
        PeerMetadataCache::new(std::path::PathBuf::from("/tmp/test-peer-cache.json"))
    }

    // ========================================================================
    // RaftApiState tests
    // ========================================================================

    #[test]
    fn test_raft_api_state_new() {
        let state = RaftApiState::new();
        assert!(state.gossip_cache.is_none());
        assert!(state.ip_blacklist.is_none());
        assert!(state.peer_cache.is_none());
        assert!(state.trusted_peers.is_none());
    }

    #[test]
    fn test_raft_api_state_with_gossip() {
        let gossip_cache = Arc::new(GossipedPeerCache::new());
        let ip_blacklist = Arc::new(test_blacklist());
        
        let state = RaftApiState::with_gossip(gossip_cache.clone(), ip_blacklist.clone());
        
        assert!(state.gossip_cache.is_some());
        assert!(state.ip_blacklist.is_some());
        assert!(state.peer_cache.is_none());
        assert!(state.trusted_peers.is_none());
    }

    #[test]
    fn test_raft_api_state_with_full_support() {
        let gossip_cache = Arc::new(GossipedPeerCache::new());
        let ip_blacklist = Arc::new(test_blacklist());
        let peer_cache = Arc::new(test_peer_cache());
        let trusted_peers = Arc::new(TrustedPeerRegistry::new());
        
        let state = RaftApiState::with_full_support(
            gossip_cache,
            ip_blacklist,
            peer_cache,
            trusted_peers,
        );
        
        assert!(state.gossip_cache.is_some());
        assert!(state.ip_blacklist.is_some());
        assert!(state.peer_cache.is_some());
        assert!(state.trusted_peers.is_some());
    }

    // ========================================================================
    // Gossip endpoint tests
    // ========================================================================

    #[tokio::test]
    async fn test_advertise_handler_gossip_not_enabled() {
        let state = RaftApiState::new(); // No gossip configured
        let app = test_router(state);

        // Create valid advertisement
        let secp = secp256k1::Secp256k1::new();
        let (private_key, _) = secp.generate_keypair(&mut rand::thread_rng());
        let ad = PeerAdvertisement::create(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "abc123".to_string(),
            &private_key,
        )
        .unwrap();

        let request = Request::builder()
            .method("POST")
            .uri("/raft/advertise")
            .header("content-type", "application/json")
            .extension(ConnectInfo(SocketAddr::from(([127, 0, 0, 1], 12345))))
            .body(Body::from(serde_json::to_string(&ad).unwrap()))
            .unwrap();

        let response = app.oneshot(request).await.unwrap();
        // Should return OK but with accepted=false
        assert_eq!(response.status(), StatusCode::OK);

        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let resp: AdvertiseResponse = serde_json::from_slice(&body).unwrap();
        assert!(!resp.accepted);
        assert_eq!(resp.reason, Some("Gossip not enabled".to_string()));
    }

    #[tokio::test]
    async fn test_peers_handler_gossip_not_enabled() {
        let state = RaftApiState::new(); // No gossip configured
        let app = test_router(state);

        let request = Request::builder()
            .method("GET")
            .uri("/raft/peers")
            .extension(ConnectInfo(SocketAddr::from(([127, 0, 0, 1], 12345))))
            .body(Body::empty())
            .unwrap();

        let response = app.oneshot(request).await.unwrap();
        assert_eq!(response.status(), StatusCode::BAD_REQUEST);
    }

    #[tokio::test]
    async fn test_peers_handler_returns_cached_peers() {
        let gossip_cache = Arc::new(GossipedPeerCache::new());
        let ip_blacklist = Arc::new(test_blacklist());
        
        // Add a peer to the cache
        let secp = secp256k1::Secp256k1::new();
        let (private_key, _) = secp.generate_keypair(&mut rand::thread_rng());
        let ad = PeerAdvertisement::create(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "abc123".to_string(),
            &private_key,
        )
        .unwrap();
        gossip_cache.add(ad).await;

        let state = RaftApiState::with_gossip(gossip_cache, ip_blacklist);
        let app = test_router(state);

        let request = Request::builder()
            .method("GET")
            .uri("/raft/peers")
            .extension(ConnectInfo(SocketAddr::from(([127, 0, 0, 1], 12345))))
            .body(Body::empty())
            .unwrap();

        let response = app.oneshot(request).await.unwrap();
        assert_eq!(response.status(), StatusCode::OK);

        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let resp: PeerListResponse = serde_json::from_slice(&body).unwrap();
        assert_eq!(resp.peers.len(), 1);
        assert_eq!(resp.peers[0].node_id, 123456);
    }

    #[tokio::test]
    async fn test_advertise_handler_accepts_valid_advertisement() {
        let gossip_cache = Arc::new(GossipedPeerCache::new());
        let ip_blacklist = Arc::new(test_blacklist());
        let state = RaftApiState::with_gossip(gossip_cache.clone(), ip_blacklist);
        let app = test_router(state);

        // Create valid advertisement
        let secp = secp256k1::Secp256k1::new();
        let (private_key, _) = secp.generate_keypair(&mut rand::thread_rng());
        let ad = PeerAdvertisement::create(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "abc123".to_string(),
            &private_key,
        )
        .unwrap();

        let request = Request::builder()
            .method("POST")
            .uri("/raft/advertise")
            .header("content-type", "application/json")
            .extension(ConnectInfo(SocketAddr::from(([127, 0, 0, 1], 12345))))
            .body(Body::from(serde_json::to_string(&ad).unwrap()))
            .unwrap();

        let response = app.oneshot(request).await.unwrap();
        assert_eq!(response.status(), StatusCode::OK);

        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let resp: AdvertiseResponse = serde_json::from_slice(&body).unwrap();
        assert!(resp.accepted);
        
        // Verify it was added to cache
        assert_eq!(gossip_cache.count().await, 1);
    }

    #[tokio::test]
    async fn test_advertise_handler_rejects_invalid_signature() {
        let gossip_cache = Arc::new(GossipedPeerCache::new());
        let ip_blacklist = Arc::new(test_blacklist());
        let state = RaftApiState::with_gossip(gossip_cache.clone(), ip_blacklist);
        let app = test_router(state);

        // Create advertisement and tamper with signature
        let secp = secp256k1::Secp256k1::new();
        let (private_key, _) = secp.generate_keypair(&mut rand::thread_rng());
        let mut ad = PeerAdvertisement::create(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "abc123".to_string(),
            &private_key,
        )
        .unwrap();
        
        // Tamper with signature
        ad.signature[0] ^= 0xFF;

        let request = Request::builder()
            .method("POST")
            .uri("/raft/advertise")
            .header("content-type", "application/json")
            .extension(ConnectInfo(SocketAddr::from(([127, 0, 0, 1], 12345))))
            .body(Body::from(serde_json::to_string(&ad).unwrap()))
            .unwrap();

        let response = app.oneshot(request).await.unwrap();
        // Should return OK with accepted=false (not a 400 error)
        assert_eq!(response.status(), StatusCode::OK);

        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let resp: AdvertiseResponse = serde_json::from_slice(&body).unwrap();
        assert!(!resp.accepted);
        
        // Cache should remain empty
        assert_eq!(gossip_cache.count().await, 0);
    }

    // ========================================================================
    // IP Blacklist tests
    // ========================================================================

    #[tokio::test]
    async fn test_advertise_handler_rejects_blacklisted_ip() {
        let gossip_cache = Arc::new(GossipedPeerCache::new());
        let ip_blacklist = Arc::new(test_blacklist());
        
        // Blacklist the requesting IP
        ip_blacklist.blacklist("127.0.0.1".parse().unwrap(), "test reason".to_string()).await;

        let state = RaftApiState::with_gossip(gossip_cache, ip_blacklist);
        let app = test_router(state);

        // Create valid advertisement
        let secp = secp256k1::Secp256k1::new();
        let (private_key, _) = secp.generate_keypair(&mut rand::thread_rng());
        let ad = PeerAdvertisement::create(
            123456,
            "192.168.1.20:8444".parse().unwrap(),
            "192.168.1.20:8443".parse().unwrap(),
            "abc123".to_string(),
            &private_key,
        )
        .unwrap();

        let request = Request::builder()
            .method("POST")
            .uri("/raft/advertise")
            .header("content-type", "application/json")
            .extension(ConnectInfo(SocketAddr::from(([127, 0, 0, 1], 12345))))
            .body(Body::from(serde_json::to_string(&ad).unwrap()))
            .unwrap();

        let response = app.oneshot(request).await.unwrap();
        assert_eq!(response.status(), StatusCode::FORBIDDEN);
    }

    #[tokio::test]
    async fn test_peers_handler_rejects_blacklisted_ip() {
        let gossip_cache = Arc::new(GossipedPeerCache::new());
        let ip_blacklist = Arc::new(test_blacklist());
        
        // Blacklist the requesting IP
        ip_blacklist.blacklist("127.0.0.1".parse().unwrap(), "test reason".to_string()).await;

        let state = RaftApiState::with_gossip(gossip_cache, ip_blacklist);
        let app = test_router(state);

        let request = Request::builder()
            .method("GET")
            .uri("/raft/peers")
            .extension(ConnectInfo(SocketAddr::from(([127, 0, 0, 1], 12345))))
            .body(Body::empty())
            .unwrap();

        let response = app.oneshot(request).await.unwrap();
        assert_eq!(response.status(), StatusCode::FORBIDDEN);
    }

    // ========================================================================
    // Revalidation endpoint tests
    // ========================================================================

    #[tokio::test]
    async fn test_revalidate_peers_no_peer_cache() {
        let gossip_cache = Arc::new(GossipedPeerCache::new());
        let ip_blacklist = Arc::new(test_blacklist());
        // No peer_cache or trusted_peers configured
        let state = RaftApiState::with_gossip(gossip_cache, ip_blacklist);
        let app = test_router(state);

        let req_body = RevalidatePeersRequest {
            revoked_measurement_ids: vec!["abc123".to_string()],
            reason: "test revocation".to_string(),
        };

        let request = Request::builder()
            .method("POST")
            .uri("/raft/revalidate-peers")
            .header("content-type", "application/json")
            .extension(ConnectInfo(SocketAddr::from(([127, 0, 0, 1], 12345))))
            .body(Body::from(serde_json::to_string(&req_body).unwrap()))
            .unwrap();

        let response = app.oneshot(request).await.unwrap();
        assert_eq!(response.status(), StatusCode::BAD_REQUEST);
    }

    #[tokio::test]
    async fn test_revalidate_peers_invalid_measurement_id() {
        let gossip_cache = Arc::new(GossipedPeerCache::new());
        let ip_blacklist = Arc::new(test_blacklist());
        let peer_cache = Arc::new(test_peer_cache());
        let trusted_peers = Arc::new(TrustedPeerRegistry::new());
        
        let state = RaftApiState::with_full_support(
            gossip_cache,
            ip_blacklist,
            peer_cache,
            trusted_peers,
        );
        let app = test_router(state);

        // Invalid hex and wrong length
        let req_body = RevalidatePeersRequest {
            revoked_measurement_ids: vec![
                "not_hex".to_string(),
                "aabbcc".to_string(), // Too short
            ],
            reason: "test revocation".to_string(),
        };

        let request = Request::builder()
            .method("POST")
            .uri("/raft/revalidate-peers")
            .header("content-type", "application/json")
            .extension(ConnectInfo(SocketAddr::from(([127, 0, 0, 1], 12345))))
            .body(Body::from(serde_json::to_string(&req_body).unwrap()))
            .unwrap();

        let response = app.oneshot(request).await.unwrap();
        // Should succeed but with 0 revocations (invalid IDs are skipped)
        assert_eq!(response.status(), StatusCode::OK);

        let body = axum::body::to_bytes(response.into_body(), usize::MAX).await.unwrap();
        let resp: RevalidatePeersResponse = serde_json::from_slice(&body).unwrap();
        assert_eq!(resp.revoked_count, 0);
    }

    // ========================================================================
    // Error response format tests
    // ========================================================================

    #[test]
    fn test_raft_api_error_bad_request() {
        let error = RaftApiError::BadRequest("test error".to_string());
        let response = error.into_response();
        assert_eq!(response.status(), StatusCode::BAD_REQUEST);
    }

    #[test]
    fn test_raft_api_error_internal() {
        let error = RaftApiError::Internal("test error".to_string());
        let response = error.into_response();
        assert_eq!(response.status(), StatusCode::INTERNAL_SERVER_ERROR);
    }

    #[test]
    fn test_raft_api_error_bootstrapping() {
        let error = RaftApiError::Bootstrapping;
        let response = error.into_response();
        assert_eq!(response.status(), StatusCode::SERVICE_UNAVAILABLE);
    }

    #[test]
    fn test_raft_api_error_forbidden() {
        let error = RaftApiError::Forbidden("test error".to_string());
        let response = error.into_response();
        assert_eq!(response.status(), StatusCode::FORBIDDEN);
    }

    // ========================================================================
    // Helper function tests
    // ========================================================================

    #[test]
    fn test_ip_to_node_id() {
        let ip = std::net::Ipv4Addr::new(192, 168, 1, 100);
        let node_id = ip_to_node_id(&ip);
        
        // 192.168.1.100 = 0xC0A80164 = 3232235876
        assert_eq!(node_id, 0xC0A80164);
    }

    #[test]
    fn test_ip_to_node_id_zero() {
        let ip = std::net::Ipv4Addr::new(0, 0, 0, 0);
        let node_id = ip_to_node_id(&ip);
        assert_eq!(node_id, 0);
    }

    #[test]
    fn test_ip_to_node_id_max() {
        let ip = std::net::Ipv4Addr::new(255, 255, 255, 255);
        let node_id = ip_to_node_id(&ip);
        assert_eq!(node_id, 0xFFFFFFFF);
    }
}
