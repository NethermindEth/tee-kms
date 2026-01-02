//! Guardian Node API - Peer discovery, attestation, and gossip endpoints.
//!
//! This module provides the HTTP API for peer-to-peer communication:
//! - `/guardian_node/attestation/:nonce` - Generate TDX attestation with nonce
//! - `/guardian_node/peers` - List known peer advertisements
//! - `/guardian_node/advertise` - Receive peer advertisement
//!
//! When a request comes from an unknown peer, a wake-up signal is sent to the
//! `PeerAttestationManager` to trigger immediate mutual attestation.

use crate::gossip::{AdvertiseResponse, GossipConfig, GossipedPeerCache, PeerAdvertisement, PeerListResponse};
use crate::trusted_peers::TrustedPeerRegistry;
use axum::{
    extract::{ConnectInfo, Path, State},
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use peer_registry::types::{ip_to_node_id, NodeId};
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::net::{Ipv4Addr, SocketAddr};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};
use tokio::net::TcpListener;
use tokio::sync::{mpsc, RwLock};
use tower_http::trace::TraceLayer;
use tracing::{debug, info, warn};

/// Capacity of the wake-up channel. Small buffer - drops if full.
pub const WAKE_UP_CHANNEL_CAPACITY: usize = 32;

// ============================================================================
// API Types
// ============================================================================

/// Generate attestation response.
#[derive(Debug, Serialize, Deserialize)]
pub struct AttestationResponse {
    /// Base64-encoded TDX quote.
    pub quote: String,
    /// RTMR measurements.
    pub rtmr_state: RtmrStateResponse,
    /// Report data (hex-encoded).
    pub report_data: String,
    /// Unix timestamp.
    pub timestamp: u64,
}

/// RTMR state response.
#[derive(Debug, Serialize, Deserialize)]
pub struct RtmrStateResponse {
    /// RTMR register 0 (hex-encoded).
    pub rtmr0: String,
    /// RTMR register 1 (hex-encoded).
    pub rtmr1: String,
    /// RTMR register 2 (hex-encoded).
    pub rtmr2: String,
    /// RTMR register 3 (hex-encoded).
    pub rtmr3: String,
}

// ============================================================================
// API State
// ============================================================================

/// Shared state for Guardian Node API.
#[derive(Clone)]
pub struct GuardianNodeApiState {
    /// This node's ID.
    pub node_id: NodeId,
    /// Gossip cache for peer advertisements.
    pub gossip_cache: Arc<GossipedPeerCache>,
    /// Gossip configuration.
    pub gossip_config: GossipConfig,
    /// Channel to wake up PeerAttestationManager for immediate attestation.
    pub wake_up_tx: mpsc::Sender<Ipv4Addr>,
    /// Set of IPs we've recently sent wake-ups for (dedup within short window).
    /// Cleared periodically by the attestation manager.
    pub recent_wake_ups: Arc<RwLock<HashSet<Ipv4Addr>>>,
}

impl GuardianNodeApiState {
    /// Create new API state.
    pub fn new(
        node_id: NodeId,
        gossip_cache: Arc<GossipedPeerCache>,
        gossip_config: GossipConfig,
        wake_up_tx: mpsc::Sender<Ipv4Addr>,
    ) -> Self {
        Self {
            node_id,
            gossip_cache,
            gossip_config,
            wake_up_tx,
            recent_wake_ups: Arc::new(RwLock::new(HashSet::new())),
        }
    }

    /// Send wake-up signal for an IP if not already trusted and not recently woken.
    async fn maybe_wake_up(&self, ip: Ipv4Addr) {
        // Skip if this is our own IP
        let peer_node_id = ip_to_node_id(&ip);
        if peer_node_id == self.node_id {
            return;
        }

        // Skip if already trusted
        if TrustedPeerRegistry::get().is_trusted(peer_node_id).await {
            debug!(peer_ip = %ip, "Peer already trusted, skipping wake-up");
            return;
        }

        // Check dedup set
        {
            let recent = self.recent_wake_ups.read().await;
            if recent.contains(&ip) {
                debug!(peer_ip = %ip, "Already sent recent wake-up, skipping");
                return;
            }
        }

        // Add to dedup set
        {
            let mut recent = self.recent_wake_ups.write().await;
            recent.insert(ip);
        }

        // Send wake-up (non-blocking)
        match self.wake_up_tx.try_send(ip) {
            Ok(()) => {
                info!(peer_ip = %ip, "Sent wake-up signal for unknown peer");
            }
            Err(mpsc::error::TrySendError::Full(_)) => {
                debug!(peer_ip = %ip, "Wake-up channel full, skipping");
            }
            Err(mpsc::error::TrySendError::Closed(_)) => {
                warn!("Wake-up channel closed");
            }
        }
    }

    /// Clear the recent wake-ups set. Called periodically by attestation manager.
    pub async fn clear_recent_wake_ups(&self) {
        let mut recent = self.recent_wake_ups.write().await;
        recent.clear();
    }
}

// ============================================================================
// API Server
// ============================================================================

/// Start the Guardian Node API server.
pub async fn start_guardian_node_api(
    state: GuardianNodeApiState,
    bind_addr: &str,
    port: u16,
) -> anyhow::Result<()> {
    let addr: SocketAddr = format!("{}:{}", bind_addr, port).parse()?;

    let app = create_guardian_node_router(state);

    info!("Starting Guardian Node API server on {}", addr);

    let listener = TcpListener::bind(addr).await?;
    axum::serve(
        listener,
        app.into_make_service_with_connect_info::<SocketAddr>(),
    )
    .await?;

    Ok(())
}

/// Create the Guardian Node API router.
pub fn create_guardian_node_router(state: GuardianNodeApiState) -> Router {
    Router::new()
        .route(
            "/guardian_node/attestation/:nonce",
            get(attestation_handler),
        )
        .route("/guardian_node/peers", get(peers_handler))
        .route("/guardian_node/advertise", post(advertise_handler))
        .layer(TraceLayer::new_for_http())
        .with_state(state)
}

// ============================================================================
// Handlers
// ============================================================================

/// Extract IPv4 address from connection info.
fn extract_ipv4(connect_info: &ConnectInfo<SocketAddr>) -> Option<Ipv4Addr> {
    match connect_info.0.ip() {
        std::net::IpAddr::V4(ip) => Some(ip),
        std::net::IpAddr::V6(ip) => {
            // Handle IPv4-mapped IPv6 addresses (::ffff:x.x.x.x)
            ip.to_ipv4_mapped()
        }
    }
}

/// Generate TDX attestation with nonce.
///
/// GET /guardian_node/attestation/:nonce
///
/// If the requester is not a trusted peer, sends a wake-up signal to trigger
/// mutual attestation.
async fn attestation_handler(
    State(state): State<GuardianNodeApiState>,
    ConnectInfo(addr): ConnectInfo<SocketAddr>,
    Path(nonce): Path<String>,
) -> Result<Json<AttestationResponse>, GuardianNodeApiError> {
    // Check TDX availability
    if !attestation::Platform::is_available() {
        return Err(GuardianNodeApiError::ServiceUnavailable(
            "TDX platform not available".to_string(),
        ));
    }

    // Send wake-up if requester is unknown
    if let Some(ipv4) = extract_ipv4(&ConnectInfo(addr)) {
        state.maybe_wake_up(ipv4).await;
    }

    // Decode nonce from hex
    let nonce_bytes = hex::decode(&nonce)
        .map_err(|e| GuardianNodeApiError::BadRequest(format!("Invalid hex nonce: {}", e)))?;

    // Prepare report_data (must be exactly 64 bytes)
    let mut report_data = [0u8; 64];
    if nonce_bytes.len() > 64 {
        return Err(GuardianNodeApiError::BadRequest(
            "Nonce must be 64 bytes or less".to_string(),
        ));
    }
    report_data[..nonce_bytes.len()].copy_from_slice(&nonce_bytes);

    // Generate attestation
    let tdx_attestation = attestation::TdxAttestation::generate(&report_data).map_err(|e| {
        GuardianNodeApiError::Internal(format!("Failed to generate attestation: {}", e))
    })?;

    use base64::Engine;

    let response = AttestationResponse {
        quote: base64::prelude::BASE64_STANDARD.encode(&tdx_attestation.quote),
        rtmr_state: RtmrStateResponse {
            rtmr0: hex::encode(tdx_attestation.rtmr_state.rtmr0),
            rtmr1: hex::encode(tdx_attestation.rtmr_state.rtmr1),
            rtmr2: hex::encode(tdx_attestation.rtmr_state.rtmr2),
            rtmr3: hex::encode(tdx_attestation.rtmr_state.rtmr3),
        },
        report_data: hex::encode(tdx_attestation.report_data),
        timestamp: tdx_attestation.timestamp,
    };

    Ok(Json(response))
}

/// List known peer advertisements.
///
/// GET /guardian_node/peers
///
/// Returns all peer advertisements from the gossip cache.
async fn peers_handler(
    State(state): State<GuardianNodeApiState>,
) -> Result<Json<PeerListResponse>, GuardianNodeApiError> {
    let peers = state.gossip_cache.get_all_advertisements().await;

    // Filter to max peers per message
    let peers: Vec<PeerAdvertisement> = peers
        .into_iter()
        .take(state.gossip_config.max_peers_per_message)
        .collect();

    Ok(Json(PeerListResponse { peers }))
}

/// Receive peer advertisement.
///
/// POST /guardian_node/advertise
///
/// Validates the advertisement signature and adds to gossip cache.
/// If the advertiser is not a trusted peer, sends a wake-up signal.
async fn advertise_handler(
    State(state): State<GuardianNodeApiState>,
    ConnectInfo(addr): ConnectInfo<SocketAddr>,
    Json(ad): Json<PeerAdvertisement>,
) -> Result<Json<AdvertiseResponse>, GuardianNodeApiError> {
    // Verify signature
    match ad.verify_signature() {
        Ok(true) => {} // Valid
        Ok(false) => {
            return Ok(Json(AdvertiseResponse {
                accepted: false,
                reason: Some("Invalid signature".to_string()),
            }));
        }
        Err(e) => {
            return Ok(Json(AdvertiseResponse {
                accepted: false,
                reason: Some(format!("Signature error: {}", e)),
            }));
        }
    }

    // Check timestamp not too old
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_secs();
    let age_hours = (now.saturating_sub(ad.timestamp)) / 3600;

    if age_hours > state.gossip_config.max_advertisement_age_hours {
        return Ok(Json(AdvertiseResponse {
            accepted: false,
            reason: Some(format!("Advertisement too old: {} hours", age_hours)),
        }));
    }

    // Skip if this is our own advertisement
    if ad.node_id == state.node_id {
        return Ok(Json(AdvertiseResponse {
            accepted: true,
            reason: None,
        }));
    }

    // Add to gossip cache
    state.gossip_cache.add(ad.clone()).await;

    info!(
        node_id = ad.node_id,
        peer_ip = %addr.ip(),
        "Received peer advertisement"
    );

    // Send wake-up if advertiser is unknown
    if let Some(ipv4) = extract_ipv4(&ConnectInfo(addr)) {
        state.maybe_wake_up(ipv4).await;
    }

    Ok(Json(AdvertiseResponse {
        accepted: true,
        reason: None,
    }))
}

// ============================================================================
// Error Handling
// ============================================================================

/// Guardian Node API error type.
#[derive(Debug)]
pub enum GuardianNodeApiError {
    /// Bad request
    BadRequest(String),
    /// Internal server error
    Internal(String),
    /// Service unavailable
    ServiceUnavailable(String),
}

impl IntoResponse for GuardianNodeApiError {
    fn into_response(self) -> Response {
        let (status, message) = match self {
            GuardianNodeApiError::BadRequest(msg) => {
                tracing::warn!("Bad request: {}", msg);
                (StatusCode::BAD_REQUEST, msg)
            }
            GuardianNodeApiError::Internal(msg) => {
                tracing::error!("Internal error: {}", msg);
                (StatusCode::INTERNAL_SERVER_ERROR, msg)
            }
            GuardianNodeApiError::ServiceUnavailable(msg) => {
                (StatusCode::SERVICE_UNAVAILABLE, msg)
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

    #[test]
    fn test_extract_ipv4_from_v4() {
        let addr = "192.168.1.100:8443".parse().unwrap();
        let connect_info = ConnectInfo(addr);
        let ipv4 = extract_ipv4(&connect_info);
        assert_eq!(ipv4, Some(Ipv4Addr::new(192, 168, 1, 100)));
    }

    #[test]
    fn test_extract_ipv4_from_mapped_v6() {
        // IPv4-mapped IPv6: ::ffff:192.168.1.100
        let addr: SocketAddr = "[::ffff:192.168.1.100]:8443".parse().unwrap();
        let connect_info = ConnectInfo(addr);
        let ipv4 = extract_ipv4(&connect_info);
        assert_eq!(ipv4, Some(Ipv4Addr::new(192, 168, 1, 100)));
    }

    #[test]
    fn test_extract_ipv4_from_pure_v6() {
        // Pure IPv6 address - no IPv4 mapping
        let addr: SocketAddr = "[2001:db8::1]:8443".parse().unwrap();
        let connect_info = ConnectInfo(addr);
        let ipv4 = extract_ipv4(&connect_info);
        assert_eq!(ipv4, None);
    }
}
