//! Public observability endpoints on isolated port with resource limits.

use axum::{
    extract::{Path, State},
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::get,
    Json, Router,
};
use common::Bytes48;
use consensus::{CacheStats, PeerMetadata, PeerMetadataCache};
use serde::Serialize;
use std::net::SocketAddr;
use std::sync::Arc;
use tokio::net::TcpListener;
use tower_http::trace::TraceLayer;
use tracing::info;

#[derive(Clone)]
pub struct ObservabilityState {
    pub peer_cache: Arc<PeerMetadataCache>,
}

impl ObservabilityState {
    pub fn new(peer_cache: Arc<PeerMetadataCache>) -> Self {
        Self { peer_cache }
    }
}

#[derive(Debug, Serialize)]
pub struct PeerDto {
    pub node_key: String,
    pub measurement_id: String,
    pub platform_id: String,
    pub ip_address: String,
    pub raft_port: u16,
    pub api_port: u16,
    pub tdx_info: TdxInfoDto,
    pub first_seen: u64,
    pub last_seen: u64,
    pub last_attestation: Option<u64>,
    pub discovery_source: String,
    pub is_trusted: bool,
    pub revoked_at: Option<u64>,
    pub revocation_reason: Option<String>,
}

#[derive(Debug, Serialize)]
pub struct TdxInfoDto {
    pub rtmr0: String,
    pub rtmr1: String,
    pub rtmr2: String,
    pub rtmr3: String,
    pub mr_td: String,
    pub mr_seam: String,
    pub mrsigner_seam: String,
    pub tcb_svn: String,
    pub td_attributes: String,
    pub xfam: String,
    pub vendor_id: String,
    pub quote_version: u16,
    pub mr_servicetd: Option<String>,
    pub tee_tcb_svn2: Option<String>,
}

impl From<&PeerMetadata> for PeerDto {
    fn from(peer: &PeerMetadata) -> Self {
        Self {
            node_key: peer.node_key.to_hex(),
            measurement_id: peer.measurement_id.to_hex(),
            platform_id: peer.platform_id.to_hex(),
            ip_address: peer.ip_address.to_string(),
            raft_port: peer.raft_port,
            api_port: peer.api_port,
            tdx_info: TdxInfoDto::from(&peer.tdx_info),
            first_seen: peer.first_seen,
            last_seen: peer.last_seen,
            last_attestation: peer.last_attestation,
            discovery_source: format!("{:?}", peer.discovery_source),
            is_trusted: peer.is_trusted,
            revoked_at: peer.revoked_at,
            revocation_reason: peer.revocation_reason.clone(),
        }
    }
}

impl From<&consensus::TdxInfo> for TdxInfoDto {
    fn from(info: &consensus::TdxInfo) -> Self {
        Self {
            rtmr0: info.rtmr0.to_hex(),
            rtmr1: info.rtmr1.to_hex(),
            rtmr2: info.rtmr2.to_hex(),
            rtmr3: info.rtmr3.to_hex(),
            mr_td: info.mr_td.to_hex(),
            mr_seam: info.mr_seam.to_hex(),
            mrsigner_seam: info.mrsigner_seam.to_hex(),
            tcb_svn: hex::encode(info.tcb_svn),
            td_attributes: hex::encode(info.td_attributes),
            xfam: hex::encode(info.xfam),
            vendor_id: hex::encode(info.vendor_id),
            quote_version: info.quote_version,
            mr_servicetd: info.mr_servicetd.map(|a| a.to_hex()),
            tee_tcb_svn2: info.tee_tcb_svn2.map(|a| hex::encode(a)),
        }
    }
}

#[derive(Debug, Serialize)]
pub struct PeersResponse {
    pub peers: Vec<PeerDto>,
    pub count: usize,
}

#[derive(Debug, Serialize)]
pub struct PeerResponse {
    pub peer: PeerDto,
}

#[derive(Debug, Serialize)]
pub struct StatsResponse {
    pub peers: CacheStats,
}

#[derive(Debug, Serialize)]
pub struct CertificatesResponse {
    pub certificates: Vec<()>,
    pub count: usize,
    pub message: String,
}

pub async fn start_observability_api(
    state: ObservabilityState,
    bind_addr: &str,
    port: u16,
) -> anyhow::Result<()> {
    let addr: SocketAddr = format!("{}:{}", bind_addr, port).parse()?;

    let app = Router::new()
        // Peer endpoints
        .route("/peers", get(list_peers))
        .route("/peers/trusted", get(list_trusted_peers))
        .route("/peers/revoked", get(list_revoked_peers))
        .route("/peers/stats", get(peer_stats))
        .route("/peers/by-ip/:ip", get(get_peer_by_ip))
        .route("/peers/:node_key", get(get_peer_by_id))
        // Certificate endpoints (stub)
        .route("/certificates", get(list_certificates_stub))
        .route("/certificates/:namespace", get(list_namespace_certificates_stub))
        // Health check
        .route("/health", get(health))
        // Middleware
        .layer(TraceLayer::new_for_http())
        .with_state(state);

    info!(
        "Starting observability API server on {} (workers: {})",
        addr,
        common::config::OBSERVABILITY_API_WORKERS
    );

    let listener = TcpListener::bind(addr).await?;
    axum::serve(listener, app).await?;

    Ok(())
}

async fn list_peers(State(state): State<ObservabilityState>) -> Json<PeersResponse> {
    let peers = state.peer_cache.get_all().await;
    let count = peers.len();
    let peers: Vec<PeerDto> = peers.iter().map(PeerDto::from).collect();

    Json(PeersResponse { peers, count })
}

async fn list_trusted_peers(State(state): State<ObservabilityState>) -> Json<PeersResponse> {
    let peers = state.peer_cache.get_trusted().await;
    let count = peers.len();
    let peers: Vec<PeerDto> = peers.iter().map(PeerDto::from).collect();

    Json(PeersResponse { peers, count })
}

async fn list_revoked_peers(State(state): State<ObservabilityState>) -> Json<PeersResponse> {
    let peers = state.peer_cache.get_revoked().await;
    let count = peers.len();
    let peers: Vec<PeerDto> = peers.iter().map(PeerDto::from).collect();

    Json(PeersResponse { peers, count })
}

async fn peer_stats(State(state): State<ObservabilityState>) -> Json<StatsResponse> {
    let stats = state.peer_cache.stats().await;
    Json(StatsResponse { peers: stats })
}

async fn get_peer_by_id(
    State(state): State<ObservabilityState>,
    Path(node_key): Path<String>,
) -> Result<Json<PeerResponse>, ObservabilityError> {
    let id_bytes = hex::decode(&node_key)
        .map_err(|e| ObservabilityError::BadRequest(format!("Invalid hex: {}", e)))?;

    if id_bytes.len() != 48 {
        return Err(ObservabilityError::BadRequest(
            "Node key (mr_td) must be 48 bytes (96 hex chars)".to_string(),
        ));
    }

    let node_key = Bytes48::from_slice(&id_bytes);

    let peer = state
        .peer_cache
        .get(&node_key)
        .await
        .ok_or(ObservabilityError::NotFound("Peer not found".to_string()))?;

    Ok(Json(PeerResponse {
        peer: PeerDto::from(&peer),
    }))
}

async fn get_peer_by_ip(
    State(state): State<ObservabilityState>,
    Path(ip): Path<String>,
) -> Result<Json<PeerResponse>, ObservabilityError> {
    let ip_addr: std::net::IpAddr = ip
        .parse()
        .map_err(|e| ObservabilityError::BadRequest(format!("Invalid IP address: {}", e)))?;

    let peer = state
        .peer_cache
        .get_by_ip(&ip_addr)
        .await
        .ok_or(ObservabilityError::NotFound("Peer not found".to_string()))?;

    Ok(Json(PeerResponse {
        peer: PeerDto::from(&peer),
    }))
}

async fn list_certificates_stub() -> Json<CertificatesResponse> {
    Json(CertificatesResponse {
        certificates: vec![],
        count: 0,
        message: "Certificate authority not yet implemented".to_string(),
    })
}

async fn list_namespace_certificates_stub(
    Path(namespace): Path<String>,
) -> Json<CertificatesResponse> {
    Json(CertificatesResponse {
        certificates: vec![],
        count: 0,
        message: format!(
            "Certificate authority not yet implemented (namespace: {})",
            namespace
        ),
    })
}

async fn health() -> Json<serde_json::Value> {
    Json(serde_json::json!({
        "status": "ok",
        "service": "observability-api"
    }))
}

#[derive(Debug)]
pub enum ObservabilityError {
    BadRequest(String),
    NotFound(String),
}

impl IntoResponse for ObservabilityError {
    fn into_response(self) -> Response {
        let (status, message) = match self {
            ObservabilityError::BadRequest(msg) => (StatusCode::BAD_REQUEST, msg),
            ObservabilityError::NotFound(msg) => (StatusCode::NOT_FOUND, msg),
        };

        let body = serde_json::json!({ "error": message });
        (status, Json(body)).into_response()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use consensus::{DiscoverySource, PeerMetadataCache, TdxInfo};
    use std::net::{IpAddr, Ipv4Addr};
    use std::path::PathBuf;

    fn mock_tdx_info() -> TdxInfo {
        TdxInfo {
            rtmr0: Bytes48::from([1u8; 48]),
            rtmr1: Bytes48::from([2u8; 48]),
            rtmr2: Bytes48::from([3u8; 48]),
            rtmr3: Bytes48::from([4u8; 48]),
            mr_td: Bytes48::from([5u8; 48]),
            mr_seam: Bytes48::from([6u8; 48]),
            mrsigner_seam: Bytes48::from([7u8; 48]),
            tcb_svn: [8u8; 16],
            td_attributes: [9u8; 8],
            xfam: [10u8; 8],
            vendor_id: [11u8; 16],
            quote_version: 4,
            mr_servicetd: None,
            tee_tcb_svn2: None,
        }
    }

    #[tokio::test]
    async fn test_peer_dto_conversion() {
        let cache = Arc::new(PeerMetadataCache::new(PathBuf::from("/tmp/test.bin")));
        let tdx_info = mock_tdx_info();

        let peer = consensus::PeerMetadata::from_attestation(
            IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100)),
            8444,
            8443,
            tdx_info,
            DiscoverySource::DirectConnection,
        );

        cache.record_peer(peer.clone()).await;

        let dto = PeerDto::from(&peer);

        assert_eq!(dto.ip_address, "192.168.1.100");
        assert_eq!(dto.raft_port, 8444);
        assert_eq!(dto.node_key.len(), 96); // 48 bytes = 96 hex chars
        assert_eq!(dto.measurement_id.len(), 64); // 32 bytes = 64 hex chars
    }
}
