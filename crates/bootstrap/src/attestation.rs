//! Background peer attestation with RAFT membership integration.
//!
//! # Overview
//!
//! The [`PeerAttestationManager`] is the bridge between peer discovery/attestation
//! and RAFT cluster membership. It:
//!
//! 1. Discovers peers via measurement registry and gossip
//! 2. Performs TDX attestation verification
//! 3. Updates [`TrustedPeerRegistry`] on success
//! 4. Responds to wake-up signals for immediate attestation of specific peers
//!
//! # Security Model
//!
//! ```text
//! ┌─────────────────────────────────────────────────────────────────┐
//! │                    PeerAttestationManager                        │
//! │                                                                  │
//! │  1. Discovery: Query registry + gossip cache                    │
//! │  2. Wake-up: Receive signals from GuardianNodeApi               │
//! │  3. Attestation: peer_registry::verify_peer()                   │
//! │  4. Trust: TrustedPeerRegistry.mark_trusted()                   │
//! │                                                                  │
//! └─────────────────────────────────────────────────────────────────┘
//!                               │
//!                               ▼
//! ┌─────────────────────────────────────────────────────────────────┐
//! │                    TrustedPeerRegistry                           │
//! │  - Router checks this before each RPC                           │
//! │  - Untrusted peers appear as "unreachable" to OpenRaft          │
//! └─────────────────────────────────────────────────────────────────┘
//! ```

use crate::gossip::GossipedPeerCache;
use crate::guardian_node_api::GuardianNodeApiState;
use crate::trusted_peers::TrustedPeerRegistry;
use peer_registry::types::{ip_to_node_id, BootstrapNode, NodeId};
use peer_registry::{IPBlacklist, MeasurementRegistryClient};
use std::collections::{HashMap, HashSet};
use std::net::{IpAddr, Ipv4Addr};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::mpsc;
use tracing::{debug, error, info, warn};

/// Default interval for attestation cycles when no retries pending.
const DEFAULT_ATTESTATION_INTERVAL_SECS: u64 = 10;

/// Interval for clearing the recent wake-ups dedup set.
const WAKE_UP_DEDUP_CLEAR_INTERVAL_SECS: u64 = 5;

/// Retry state for peer attestation attempts
struct PeerRetryState {
    last_attempt: Option<Instant>,
    retry_count: u32,
    next_retry: Instant,
}

impl PeerRetryState {
    fn new() -> Self {
        Self {
            last_attempt: None,
            retry_count: 0,
            next_retry: Instant::now(),
        }
    }

    fn record_success(&mut self) {
        self.last_attempt = Some(Instant::now());
        self.retry_count = 0;
    }

    fn record_failure(&mut self) {
        self.last_attempt = Some(Instant::now());
        self.retry_count += 1;
        self.next_retry = Instant::now() + calculate_backoff(self.retry_count);
    }

    fn should_retry(&self) -> bool {
        Instant::now() >= self.next_retry
    }
}

fn calculate_backoff(retry_count: u32) -> Duration {
    match retry_count {
        0 => Duration::from_secs(1),
        1 => Duration::from_secs(2),
        2 => Duration::from_secs(5),
        3 => Duration::from_secs(10),
        4 => Duration::from_secs(15),
        5 => Duration::from_secs(30),
        6 => Duration::from_secs(60),
        _ => Duration::from_secs(300), // Cap at 5 minutes
    }
}

/// Result of successful peer attestation verification.
pub struct AttestationResult {
    /// SHA256 hash of concatenated RTMRs (hex-encoded)
    pub measurement_hash: String,
    /// The RTMR values from the attestation
    pub rtmr_state: attestation::RtmrState,
}

/// Background peer attestation manager.
///
/// Runs as a background task, continuously:
/// 1. Discovering peers from registry and gossip
/// 2. Receiving wake-up signals from GuardianNodeApi for immediate attestation
/// 3. Attempting attestation with exponential backoff
/// 4. Updating trusted peer registry on success
///
/// Uses the global `TrustedPeerRegistry` singleton (must be initialized before creating).
pub struct PeerAttestationManager {
    node_id: NodeId,
    registry_client: MeasurementRegistryClient,
    namespace: String,
    retry_states: HashMap<NodeId, PeerRetryState>,
    gossip_cache: Option<Arc<GossipedPeerCache>>,
    ip_blacklist: Option<Arc<IPBlacklist>>,
    wake_up_rx: Option<mpsc::Receiver<Ipv4Addr>>,
    api_state: Option<GuardianNodeApiState>,
    /// IPs that have been processed via wake-up in this cycle (dedup).
    pending_wake_ups: HashSet<Ipv4Addr>,
}

impl PeerAttestationManager {
    /// Create a basic manager without gossip integration.
    ///
    /// # Panics
    ///
    /// Panics if `TrustedPeerRegistry::init()` was not called first.
    pub fn new(node_id: NodeId, registry_url: String, namespace: String) -> Self {
        // Verify singleton is initialized
        let _ = TrustedPeerRegistry::get();

        Self {
            node_id,
            registry_client: MeasurementRegistryClient::new(registry_url),
            namespace,
            retry_states: HashMap::new(),
            gossip_cache: None,
            ip_blacklist: None,
            wake_up_rx: None,
            api_state: None,
            pending_wake_ups: HashSet::new(),
        }
    }

    /// Create manager with gossip and wake-up support.
    ///
    /// # Panics
    ///
    /// Panics if `TrustedPeerRegistry::init()` was not called first.
    pub fn with_gossip(
        node_id: NodeId,
        registry_url: String,
        namespace: String,
        gossip_cache: Arc<GossipedPeerCache>,
        ip_blacklist: Arc<IPBlacklist>,
        wake_up_rx: mpsc::Receiver<Ipv4Addr>,
        api_state: GuardianNodeApiState,
    ) -> Self {
        // Verify singleton is initialized
        let _ = TrustedPeerRegistry::get();

        Self {
            node_id,
            registry_client: MeasurementRegistryClient::new(registry_url),
            namespace,
            retry_states: HashMap::new(),
            gossip_cache: Some(gossip_cache),
            ip_blacklist: Some(ip_blacklist),
            wake_up_rx: Some(wake_up_rx),
            api_state: Some(api_state),
            pending_wake_ups: HashSet::new(),
        }
    }

    /// Run the attestation manager forever.
    ///
    /// Uses `select!` to handle both:
    /// - Wake-up signals from GuardianNodeApi (immediate attestation)
    /// - Periodic attestation cycles (registry + gossip discovery)
    pub async fn run(mut self) -> ! {
        info!("Peer attestation manager started");

        let mut last_dedup_clear = Instant::now();

        loop {
            // Calculate next wakeup time for periodic cycle
            let next_cycle = self
                .retry_states
                .values()
                .map(|s| s.next_retry)
                .min()
                .unwrap_or_else(|| {
                    Instant::now() + Duration::from_secs(DEFAULT_ATTESTATION_INTERVAL_SECS)
                });

            let sleep_duration = next_cycle
                .saturating_duration_since(Instant::now())
                .max(Duration::from_secs(1));

            // Handle wake-ups or periodic cycle
            if let Some(ref mut wake_up_rx) = self.wake_up_rx {
                tokio::select! {
                    // Wake-up signal received - immediate attestation for specific peer
                    Some(ip) = wake_up_rx.recv() => {
                        self.handle_wake_up(ip).await;
                    }
                    // Periodic attestation cycle
                    _ = tokio::time::sleep(sleep_duration) => {
                        self.attestation_cycle().await;
                    }
                }
            } else {
                // No wake-up channel, just do periodic cycles
                tokio::time::sleep(sleep_duration).await;
                self.attestation_cycle().await;
            }

            // Periodically clear dedup sets
            if last_dedup_clear.elapsed()
                >= Duration::from_secs(WAKE_UP_DEDUP_CLEAR_INTERVAL_SECS)
            {
                self.pending_wake_ups.clear();
                if let Some(ref api_state) = self.api_state {
                    api_state.clear_recent_wake_ups().await;
                }
                last_dedup_clear = Instant::now();
            }
        }
    }

    /// Handle a wake-up signal for immediate attestation of a specific peer.
    async fn handle_wake_up(&mut self, ip: Ipv4Addr) {
        // Dedup - skip if we already processed this IP recently
        if self.pending_wake_ups.contains(&ip) {
            debug!(peer_ip = %ip, "Already processed wake-up for this IP, skipping");
            return;
        }
        self.pending_wake_ups.insert(ip);

        let node_id = ip_to_node_id(&ip);

        // Skip if already trusted
        if TrustedPeerRegistry::get().is_trusted(node_id).await {
            debug!(peer_ip = %ip, node_id = node_id, "Peer already trusted, skipping wake-up");
            return;
        }

        info!(peer_ip = %ip, node_id = node_id, "Wake-up received, attempting immediate attestation");

        // Create a BootstrapNode for this IP with default ports
        let peer = BootstrapNode {
            ip_address: ip,
            raft_port: common::config::CONSENSUS_API_PORT,
            api_port: common::config::ATTESTATION_SERVICE_PORT,
        };

        self.try_attest_peer(&peer).await;
    }

    /// Run a single attestation cycle - discover and attest peers.
    pub async fn attestation_cycle(&mut self) {
        // Query registry for bootstrap nodes
        let registry_nodes = match self.registry_client.get_nodes(&self.namespace).await {
            Ok(nodes) => nodes,
            Err(e) => {
                error!("Failed to query measurement registry: {}", e);
                vec![]
            }
        };

        // Merge with gossip cache if available
        let mut all_nodes = registry_nodes;
        if let Some(ref gossip_cache) = self.gossip_cache {
            let gossip_nodes = gossip_cache.get_all().await;
            all_nodes.extend(gossip_nodes);
        }

        // Deduplicate by node_id
        let mut seen = HashSet::new();
        let peers_to_check: Vec<BootstrapNode> = all_nodes
            .into_iter()
            .filter(|node| {
                let peer_node_id = ip_to_node_id(&node.ip_address);
                peer_node_id != self.node_id && seen.insert(peer_node_id)
            })
            .collect();

        // Attempt attestation for each peer
        for peer in peers_to_check {
            self.try_attest_peer(&peer).await;
        }
    }

    /// Attempt to attest a single peer.
    async fn try_attest_peer(&mut self, peer: &BootstrapNode) {
        let peer_node_id = ip_to_node_id(&peer.ip_address);
        let peer_ip = IpAddr::V4(peer.ip_address);

        // Check IP blacklist
        if let Some(ref blacklist) = self.ip_blacklist {
            if blacklist.is_blacklisted(peer_ip) {
                debug!(peer_ip = %peer_ip, "Skipping blacklisted IP");
                return;
            }
        }

        // Skip if already trusted
        if TrustedPeerRegistry::get().is_trusted(peer_node_id).await {
            return;
        }

        // Check backoff timer
        let retry_state = self
            .retry_states
            .entry(peer_node_id)
            .or_insert_with(PeerRetryState::new);

        if !retry_state.should_retry() {
            return;
        }

        debug!(
            peer_node_id = peer_node_id,
            retry_count = retry_state.retry_count,
            "Attempting peer attestation"
        );

        // Attempt attestation using peer_registry crate
        match peer_registry::verify_peer(
            &self.registry_client,
            &self.namespace,
            peer_node_id,
            &peer.ip_address,
            peer.api_port,
        )
        .await
        {
            Ok(result) => {
                retry_state.record_success();

                // Build socket addresses
                let raft_addr = std::net::SocketAddr::new(peer_ip, peer.raft_port);
                let api_addr = std::net::SocketAddr::new(peer_ip, peer.api_port);

                // Mark peer as trusted with its addresses
                TrustedPeerRegistry::get()
                    .mark_trusted(peer_node_id, raft_addr, api_addr)
                    .await;

                info!(
                    peer_ip = %peer.ip_address,
                    peer_node_id = peer_node_id,
                    measurement_hash = %result.measurement_hash,
                    "Peer attestation successful"
                );
            }
            Err(e) => {
                if e.should_blacklist() {
                    warn!(
                        peer_ip = %peer.ip_address,
                        "Peer attestation failed (blacklisting): {}", e
                    );
                    if let Some(ref blacklist) = self.ip_blacklist {
                        blacklist.add(peer_ip, format!("Attestation failed: {}", e));
                    }
                } else {
                    debug!(
                        peer_ip = %peer.ip_address,
                        "Peer attestation failed (will retry): {}", e
                    );
                }

                retry_state.record_failure();
            }
        }
    }

    /// Get the number of trusted peers.
    pub async fn trusted_count(&self) -> usize {
        TrustedPeerRegistry::get().trusted_count().await
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_calculate_backoff_sequence() {
        assert_eq!(calculate_backoff(0), Duration::from_secs(1));
        assert_eq!(calculate_backoff(1), Duration::from_secs(2));
        assert_eq!(calculate_backoff(2), Duration::from_secs(5));
        assert_eq!(calculate_backoff(3), Duration::from_secs(10));
        assert_eq!(calculate_backoff(4), Duration::from_secs(15));
        assert_eq!(calculate_backoff(5), Duration::from_secs(30));
        assert_eq!(calculate_backoff(6), Duration::from_secs(60));
        assert_eq!(calculate_backoff(7), Duration::from_secs(300));
        assert_eq!(calculate_backoff(100), Duration::from_secs(300)); // Capped
    }

    #[test]
    fn test_peer_retry_state_new() {
        let state = PeerRetryState::new();
        assert!(state.last_attempt.is_none());
        assert_eq!(state.retry_count, 0);
        assert!(state.should_retry()); // Should be ready immediately
    }

    #[test]
    fn test_peer_retry_state_record_failure() {
        let mut state = PeerRetryState::new();
        state.record_failure();

        assert!(state.last_attempt.is_some());
        assert_eq!(state.retry_count, 1);
        // Should not be ready to retry immediately (backoff applied)
        assert!(!state.should_retry());
    }

    #[test]
    fn test_peer_retry_state_record_success() {
        let mut state = PeerRetryState::new();
        state.record_failure();
        state.record_failure();
        assert_eq!(state.retry_count, 2);

        state.record_success();
        assert_eq!(state.retry_count, 0);
        assert!(state.last_attempt.is_some());
    }

    // Note: PeerAttestationManager tests require the global TrustedPeerRegistry
    // singleton to be initialized, so they are in integration tests.
}
