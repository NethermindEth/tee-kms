//! Peer metadata cache for observability.
//!
//! NOT a security boundary - TrustedPeerRegistry is the sole authority for trust decisions.
//! This cache stores full TDX info for API consumers, keyed by mr_td (unique per TD instance).

use common::{Bytes32, Bytes48};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::net::IpAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};
use tokio::sync::RwLock;
use tracing::{debug, info, warn};

/// SHA256(RTMR0 || RTMR1 || RTMR2 || RTMR3) - identifies software stack.
pub type MeasurementId = Bytes32;

/// SHA256(mr_seam || tcb_svn || vendor_id) - identifies CPU/platform.
pub type PlatformId = Bytes32;

/// mr_td - unique identifier for each TD instance.
pub type NodeKey = Bytes48;

/// Compute the measurement ID from RTMRs.
pub fn compute_measurement_id(
    rtmr0: &Bytes48,
    rtmr1: &Bytes48,
    rtmr2: &Bytes48,
    rtmr3: &Bytes48,
) -> MeasurementId {
    let mut hasher = Sha256::new();
    hasher.update(rtmr0.as_bytes());
    hasher.update(rtmr1.as_bytes());
    hasher.update(rtmr2.as_bytes());
    hasher.update(rtmr3.as_bytes());
    Bytes32::from_slice(&hasher.finalize())
}

/// Compute the platform ID from mr_seam, tcb_svn, and vendor_id.
pub fn compute_platform_id(
    mr_seam: &Bytes48,
    tcb_svn: &[u8; 16],
    vendor_id: &[u8; 16],
) -> PlatformId {
    let mut hasher = Sha256::new();
    hasher.update(mr_seam.as_bytes());
    hasher.update(tcb_svn);
    hasher.update(vendor_id);
    Bytes32::from_slice(&hasher.finalize())
}

/// Full TDX quote fields for observability.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct TdxInfo {
    /// RTMR0
    pub rtmr0: Bytes48,
    /// RTMR1
    pub rtmr1: Bytes48,
    /// RTMR2
    pub rtmr2: Bytes48,
    /// RTMR3
    pub rtmr3: Bytes48,
    /// MR_TD - unique per TD instance
    pub mr_td: Bytes48,
    /// MR_SEAM
    pub mr_seam: Bytes48,
    /// MRSIGNER_SEAM
    pub mrsigner_seam: Bytes48,
    /// TCB SVN
    pub tcb_svn: [u8; 16],
    /// TD attributes
    pub td_attributes: [u8; 8],
    /// XFAM
    pub xfam: [u8; 8],
    /// Vendor ID
    pub vendor_id: [u8; 16],
    /// Quote version
    pub quote_version: u16,
    /// MR_SERVICETD (TDX 1.5+)
    pub mr_servicetd: Option<Bytes48>,
    /// TEE TCB SVN2 (TDX 1.5+)
    pub tee_tcb_svn2: Option<[u8; 16]>,
}

impl TdxInfo {
    /// Create TdxInfo from attestation types.
    pub fn from_attestation(
        rtmr_state: &attestation::RtmrState,
        quote: &attestation::quote::Quote,
    ) -> Self {
        let (tcb_svn, vendor_id, quote_version) = match quote {
            attestation::quote::Quote::V4 { header, body } => {
                let mut tcb = [0u8; 16];
                tcb.copy_from_slice(&body.tcb_svn);
                (tcb, header.vendor_id, 4)
            }
            attestation::quote::Quote::V5 { header, body, .. } => {
                let tcb = match body {
                    attestation::quote::QuoteV5Body::Tdx10(b) => {
                        let mut t = [0u8; 16];
                        t.copy_from_slice(&b.tcb_svn);
                        t
                    }
                    attestation::quote::QuoteV5Body::Tdx15(b) => {
                        let mut t = [0u8; 16];
                        t.copy_from_slice(&b.tcb_svn);
                        t
                    }
                };
                (tcb, header.vendor_id, 5)
            }
        };

        let (mr_td, mr_seam, mrsigner_seam, td_attributes, xfam, mr_servicetd, tee_tcb_svn2) =
            match quote {
                attestation::quote::Quote::V4 { body, .. } => (
                    Bytes48::from(body.mr_td),
                    Bytes48::from(body.mr_seam),
                    Bytes48::from(body.mrsigner_seam),
                    body.td_attributes,
                    body.xfam,
                    None,
                    None,
                ),
                attestation::quote::Quote::V5 { body, .. } => match body {
                    attestation::quote::QuoteV5Body::Tdx10(b) => (
                        Bytes48::from(b.mr_td),
                        Bytes48::from(b.mr_seam),
                        Bytes48::from(b.mrsigner_seam),
                        b.td_attributes,
                        b.xfam,
                        None,
                        None,
                    ),
                    attestation::quote::QuoteV5Body::Tdx15(b) => (
                        Bytes48::from(b.mr_td),
                        Bytes48::from(b.mr_seam),
                        Bytes48::from(b.mrsigner_seam),
                        b.td_attributes,
                        b.xfam,
                        Some(Bytes48::from(b.mr_servicetd)),
                        Some(b.tee_tcb_svn2),
                    ),
                },
            };

        Self {
            rtmr0: Bytes48::from(rtmr_state.rtmr0),
            rtmr1: Bytes48::from(rtmr_state.rtmr1),
            rtmr2: Bytes48::from(rtmr_state.rtmr2),
            rtmr3: Bytes48::from(rtmr_state.rtmr3),
            mr_td,
            mr_seam,
            mrsigner_seam,
            tcb_svn,
            td_attributes,
            xfam,
            vendor_id,
            quote_version,
            mr_servicetd,
            tee_tcb_svn2,
        }
    }

    /// Compute measurement ID for this TDX info.
    pub fn measurement_id(&self) -> MeasurementId {
        compute_measurement_id(&self.rtmr0, &self.rtmr1, &self.rtmr2, &self.rtmr3)
    }

    /// Compute platform ID for this TDX info.
    pub fn platform_id(&self) -> PlatformId {
        compute_platform_id(&self.mr_seam, &self.tcb_svn, &self.vendor_id)
    }

    /// Returns the unique node key (mr_td).
    pub fn node_key(&self) -> NodeKey {
        self.mr_td
    }
}

/// How a peer was discovered.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub enum DiscoverySource {
    /// From the measurement registry
    MeasurementRegistry,
    /// From peer gossip
    GossipAdvertisement,
    /// From direct connection
    DirectConnection,
}

/// Metadata about a peer for observability.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PeerMetadata {
    /// Unique identifier (mr_td)
    pub node_key: NodeKey,
    /// Software measurement hash
    pub measurement_id: MeasurementId,
    /// Platform/CPU hash
    pub platform_id: PlatformId,
    /// Peer IP address
    pub ip_address: IpAddr,
    /// RAFT port
    pub raft_port: u16,
    /// API port
    pub api_port: u16,
    /// Full TDX attestation info
    pub tdx_info: TdxInfo,
    /// First seen timestamp (Unix seconds)
    pub first_seen: u64,
    /// Last seen timestamp (Unix seconds)
    pub last_seen: u64,
    /// Last attestation timestamp (Unix seconds)
    pub last_attestation: Option<u64>,
    /// How this peer was discovered
    pub discovery_source: DiscoverySource,
    /// Mirrors TrustedPeerRegistry for API convenience.
    pub is_trusted: bool,
    /// When the peer was revoked (Unix seconds)
    pub revoked_at: Option<u64>,
    /// Reason for revocation
    pub revocation_reason: Option<String>,
}

impl PeerMetadata {
    /// Create peer metadata from attestation data.
    pub fn from_attestation(
        ip_address: IpAddr,
        raft_port: u16,
        api_port: u16,
        tdx_info: TdxInfo,
        discovery_source: DiscoverySource,
    ) -> Self {
        let now = unix_timestamp_now();
        Self {
            node_key: tdx_info.node_key(),
            measurement_id: tdx_info.measurement_id(),
            platform_id: tdx_info.platform_id(),
            ip_address,
            raft_port,
            api_port,
            tdx_info,
            first_seen: now,
            last_seen: now,
            last_attestation: Some(now),
            discovery_source,
            is_trusted: false,
            revoked_at: None,
            revocation_reason: None,
        }
    }
}

/// Result of `record_peer`.
#[derive(Debug, Clone)]
pub enum RecordResult {
    /// New peer was added
    Added,
    /// Existing peer was updated
    Updated,
}

#[derive(Serialize, Deserialize)]
struct CacheSnapshot {
    version: u32,
    saved_at: u64,
    peers: HashMap<NodeKey, PeerMetadata>,
}

const CACHE_SNAPSHOT_VERSION: u32 = 2; // Bumped due to key change

/// Thread-safe peer metadata cache with hourly disk persistence.
/// Keyed by mr_td (unique per TD instance).
#[derive(Clone)]
pub struct PeerMetadataCache {
    peers: Arc<RwLock<HashMap<NodeKey, PeerMetadata>>>,
    persistence_path: PathBuf,
}

impl PeerMetadataCache {
    /// Create a new peer metadata cache.
    pub fn new(persistence_path: PathBuf) -> Self {
        Self {
            peers: Arc::new(RwLock::new(HashMap::new())),
            persistence_path,
        }
    }

    /// Returns Ok(true) if loaded, Ok(false) if file doesn't exist.
    pub async fn load_from_disk(&self) -> std::io::Result<bool> {
        let bytes = match tokio::fs::read(&self.persistence_path).await {
            Ok(b) => b,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                return Ok(false);
            }
            Err(e) => return Err(e),
        };

        let snapshot: CacheSnapshot = bincode::deserialize(&bytes).map_err(|e| {
            std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                format!("Failed to deserialize cache: {}", e),
            )
        })?;

        if snapshot.version != CACHE_SNAPSHOT_VERSION {
            return Err(std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                format!(
                    "Unsupported cache version: {} (expected {})",
                    snapshot.version, CACHE_SNAPSHOT_VERSION
                ),
            ));
        }

        let mut peers = self.peers.write().await;
        *peers = snapshot.peers;

        info!(
            peer_count = peers.len(),
            snapshot_age_secs = unix_timestamp_now().saturating_sub(snapshot.saved_at),
            "Loaded peer cache from disk"
        );

        Ok(true)
    }

    /// Atomic write (temp file + rename).
    pub async fn persist_to_disk(&self) -> std::io::Result<()> {
        let peers = self.peers.read().await.clone();

        let snapshot = CacheSnapshot {
            version: CACHE_SNAPSHOT_VERSION,
            saved_at: unix_timestamp_now(),
            peers,
        };

        let bytes = bincode::serialize(&snapshot).map_err(|e| {
            std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                format!("Failed to serialize cache: {}", e),
            )
        })?;

        let temp_path = self.persistence_path.with_extension("tmp");

        if let Some(parent) = self.persistence_path.parent() {
            tokio::fs::create_dir_all(parent).await?;
        }

        tokio::fs::write(&temp_path, &bytes).await?;
        tokio::fs::rename(&temp_path, &self.persistence_path).await?;

        debug!(
            peer_count = snapshot.peers.len(),
            bytes = bytes.len(),
            "Persisted peer cache to disk"
        );

        Ok(())
    }

    /// Get peer by node key.
    pub async fn get(&self, key: &NodeKey) -> Option<PeerMetadata> {
        self.peers.read().await.get(key).cloned()
    }

    /// Get peer by IP address.
    pub async fn get_by_ip(&self, ip: &IpAddr) -> Option<PeerMetadata> {
        self.peers
            .read()
            .await
            .values()
            .find(|p| p.ip_address == *ip)
            .cloned()
    }

    /// Find all peers with a given measurement_id (software hash).
    /// Multiple peers can share the same measurement_id if they run the same software.
    pub async fn get_by_measurement_id(&self, measurement_id: &MeasurementId) -> Vec<PeerMetadata> {
        self.peers
            .read()
            .await
            .values()
            .filter(|p| p.measurement_id == *measurement_id)
            .cloned()
            .collect()
    }

    /// Get all peers.
    pub async fn get_all(&self) -> Vec<PeerMetadata> {
        self.peers.read().await.values().cloned().collect()
    }

    /// Get all trusted peers.
    pub async fn get_trusted(&self) -> Vec<PeerMetadata> {
        self.peers
            .read()
            .await
            .values()
            .filter(|p| p.is_trusted && p.revoked_at.is_none())
            .cloned()
            .collect()
    }

    /// Get all revoked peers.
    pub async fn get_revoked(&self) -> Vec<PeerMetadata> {
        self.peers
            .read()
            .await
            .values()
            .filter(|p| p.revoked_at.is_some())
            .cloned()
            .collect()
    }

    /// Get the total number of peers.
    pub async fn count(&self) -> usize {
        self.peers.read().await.len()
    }

    /// Get the number of trusted peers.
    pub async fn trusted_count(&self) -> usize {
        self.peers
            .read()
            .await
            .values()
            .filter(|p| p.is_trusted && p.revoked_at.is_none())
            .count()
    }

    /// Get cache statistics.
    pub async fn stats(&self) -> CacheStats {
        let peers = self.peers.read().await;

        let mut stats = CacheStats::default();
        stats.total = peers.len();

        for peer in peers.values() {
            if peer.is_trusted && peer.revoked_at.is_none() {
                stats.trusted += 1;
            }
            if peer.revoked_at.is_some() {
                stats.revoked += 1;
            }
            match peer.discovery_source {
                DiscoverySource::MeasurementRegistry => stats.from_registry += 1,
                DiscoverySource::GossipAdvertisement => stats.from_gossip += 1,
                DiscoverySource::DirectConnection => stats.from_direct += 1,
            }
        }

        stats
    }

    /// Record a peer (add or update).
    pub async fn record_peer(&self, metadata: PeerMetadata) -> RecordResult {
        let mut peers = self.peers.write().await;
        let key = metadata.node_key;

        if let Some(existing) = peers.get_mut(&key) {
            existing.ip_address = metadata.ip_address;
            existing.last_seen = unix_timestamp_now();
            if metadata.last_attestation.is_some() {
                existing.last_attestation = metadata.last_attestation;
            }
            return RecordResult::Updated;
        }

        info!(
            node_key = %key,
            ip = %metadata.ip_address,
            source = ?metadata.discovery_source,
            "New peer added to cache"
        );

        peers.insert(key, metadata);
        RecordResult::Added
    }

    /// Update trust status for a peer.
    pub async fn update_trust_status(&self, key: &NodeKey, trusted: bool) {
        let mut peers = self.peers.write().await;
        if let Some(peer) = peers.get_mut(key) {
            peer.is_trusted = trusted;
            peer.last_seen = unix_timestamp_now();
            debug!(
                node_key = %key,
                trusted = trusted,
                "Updated peer trust status"
            );
        }
    }

    /// Revoke a peer with a reason.
    pub async fn revoke_peer(&self, key: &NodeKey, reason: &str) {
        let mut peers = self.peers.write().await;
        if let Some(peer) = peers.get_mut(key) {
            peer.is_trusted = false;
            peer.revoked_at = Some(unix_timestamp_now());
            peer.revocation_reason = Some(reason.to_string());

            warn!(
                node_key = %key,
                ip = %peer.ip_address,
                reason = %reason,
                "Peer revoked"
            );
        }
    }

    /// Touch a peer to update last_seen.
    pub async fn touch(&self, key: &NodeKey) {
        let mut peers = self.peers.write().await;
        if let Some(peer) = peers.get_mut(key) {
            peer.last_seen = unix_timestamp_now();
        }
    }

    /// Remove a peer from the cache.
    pub async fn remove(&self, key: &NodeKey) {
        let mut peers = self.peers.write().await;
        if let Some(peer) = peers.remove(key) {
            info!(
                node_key = %key,
                ip = %peer.ip_address,
                "Removed peer from cache"
            );
        }
    }

    /// Get all node keys.
    pub async fn get_all_node_keys(&self) -> Vec<NodeKey> {
        self.peers.read().await.keys().copied().collect()
    }
}

/// Statistics about the peer cache.
#[derive(Debug, Default, Clone, Serialize)]
pub struct CacheStats {
    /// Total number of peers
    pub total: usize,
    /// Number of trusted peers
    pub trusted: usize,
    /// Number of revoked peers
    pub revoked: usize,
    /// Peers from registry
    pub from_registry: usize,
    /// Peers from gossip
    pub from_gossip: usize,
    /// Peers from direct connection
    pub from_direct: usize,
}

fn unix_timestamp_now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::Ipv4Addr;
    use tempfile::tempdir;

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

    fn mock_peer(ip: IpAddr, mr_td: [u8; 48]) -> PeerMetadata {
        let mut tdx_info = mock_tdx_info();
        tdx_info.mr_td = Bytes48::from(mr_td);
        PeerMetadata::from_attestation(ip, 8444, 8443, tdx_info, DiscoverySource::DirectConnection)
    }

    #[test]
    fn test_compute_measurement_id() {
        let id1 = compute_measurement_id(
            &Bytes48::from([1u8; 48]),
            &Bytes48::from([2u8; 48]),
            &Bytes48::from([3u8; 48]),
            &Bytes48::from([4u8; 48]),
        );
        let id2 = compute_measurement_id(
            &Bytes48::from([1u8; 48]),
            &Bytes48::from([2u8; 48]),
            &Bytes48::from([3u8; 48]),
            &Bytes48::from([4u8; 48]),
        );
        let id3 = compute_measurement_id(
            &Bytes48::from([1u8; 48]),
            &Bytes48::from([2u8; 48]),
            &Bytes48::from([3u8; 48]),
            &Bytes48::from([5u8; 48]),
        );

        assert_eq!(id1, id2);
        assert_ne!(id1, id3);
    }

    #[tokio::test]
    async fn test_cache_new() {
        let cache = PeerMetadataCache::new(PathBuf::from("/tmp/test_cache.bin"));
        assert_eq!(cache.count().await, 0);
    }

    #[tokio::test]
    async fn test_record_new_peer() {
        let cache = PeerMetadataCache::new(PathBuf::from("/tmp/test_cache.bin"));
        let peer = mock_peer(IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100)), [5u8; 48]);

        let result = cache.record_peer(peer.clone()).await;
        assert!(matches!(result, RecordResult::Added));
        assert_eq!(cache.count().await, 1);

        let retrieved = cache.get(&peer.node_key).await;
        assert!(retrieved.is_some());
        assert_eq!(retrieved.unwrap().ip_address, peer.ip_address);
    }

    #[tokio::test]
    async fn test_multiple_peers_same_measurement() {
        let cache = PeerMetadataCache::new(PathBuf::from("/tmp/test_cache.bin"));

        // Two peers with same software but different mr_td (different VMs)
        let peer1 = mock_peer(IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100)), [1u8; 48]);
        let peer2 = mock_peer(IpAddr::V4(Ipv4Addr::new(192, 168, 1, 101)), [2u8; 48]);

        // Same software measurement
        assert_eq!(peer1.measurement_id, peer2.measurement_id);
        // Different node keys (mr_td)
        assert_ne!(peer1.node_key, peer2.node_key);

        let r1 = cache.record_peer(peer1).await;
        let r2 = cache.record_peer(peer2).await;

        assert!(matches!(r1, RecordResult::Added));
        assert!(matches!(r2, RecordResult::Added));
        assert_eq!(cache.count().await, 2);
    }

    #[tokio::test]
    async fn test_record_update_existing() {
        let cache = PeerMetadataCache::new(PathBuf::from("/tmp/test_cache.bin"));
        let peer = mock_peer(IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100)), [5u8; 48]);

        cache.record_peer(peer.clone()).await;
        let result = cache.record_peer(peer.clone()).await;

        assert!(matches!(result, RecordResult::Updated));
        assert_eq!(cache.count().await, 1);
    }

    #[tokio::test]
    async fn test_get_by_ip() {
        let cache = PeerMetadataCache::new(PathBuf::from("/tmp/test_cache.bin"));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));
        let peer = mock_peer(ip, [5u8; 48]);

        cache.record_peer(peer.clone()).await;

        let retrieved = cache.get_by_ip(&ip).await;
        assert!(retrieved.is_some());
        assert_eq!(retrieved.unwrap().node_key, peer.node_key);

        let not_found = cache
            .get_by_ip(&IpAddr::V4(Ipv4Addr::new(10, 0, 0, 1)))
            .await;
        assert!(not_found.is_none());
    }

    #[tokio::test]
    async fn test_trust_status() {
        let cache = PeerMetadataCache::new(PathBuf::from("/tmp/test_cache.bin"));
        let peer = mock_peer(IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100)), [5u8; 48]);
        let key = peer.node_key;

        cache.record_peer(peer).await;
        assert!(!cache.get(&key).await.unwrap().is_trusted);

        cache.update_trust_status(&key, true).await;
        assert!(cache.get(&key).await.unwrap().is_trusted);
        assert_eq!(cache.get_trusted().await.len(), 1);

        cache.update_trust_status(&key, false).await;
        assert!(!cache.get(&key).await.unwrap().is_trusted);
        assert_eq!(cache.get_trusted().await.len(), 0);
    }

    #[tokio::test]
    async fn test_revoke_peer() {
        let cache = PeerMetadataCache::new(PathBuf::from("/tmp/test_cache.bin"));
        let peer = mock_peer(IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100)), [5u8; 48]);
        let key = peer.node_key;

        cache.record_peer(peer).await;
        cache.update_trust_status(&key, true).await;
        assert_eq!(cache.get_trusted().await.len(), 1);

        cache
            .revoke_peer(&key, "Measurement revoked in registry")
            .await;

        let revoked = cache.get(&key).await.unwrap();
        assert!(!revoked.is_trusted);
        assert!(revoked.revoked_at.is_some());
        assert_eq!(
            revoked.revocation_reason.as_deref(),
            Some("Measurement revoked in registry")
        );

        assert_eq!(cache.get_trusted().await.len(), 0);
        assert_eq!(cache.get_revoked().await.len(), 1);
    }

    #[tokio::test]
    async fn test_persistence_roundtrip() {
        let dir = tempdir().unwrap();
        let path = dir.path().join("cache.bin");

        let cache1 = PeerMetadataCache::new(path.clone());
        let peer1 = mock_peer(IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100)), [1u8; 48]);
        let peer2 = mock_peer(IpAddr::V4(Ipv4Addr::new(192, 168, 1, 101)), [2u8; 48]);

        cache1.record_peer(peer1.clone()).await;
        cache1.record_peer(peer2.clone()).await;
        cache1.update_trust_status(&peer1.node_key, true).await;

        cache1.persist_to_disk().await.unwrap();

        let cache2 = PeerMetadataCache::new(path);
        let loaded = cache2.load_from_disk().await.unwrap();
        assert!(loaded);

        assert_eq!(cache2.count().await, 2);
        assert!(cache2.get(&peer1.node_key).await.is_some());
        assert!(cache2.get(&peer2.node_key).await.is_some());
        assert!(cache2.get(&peer1.node_key).await.unwrap().is_trusted);
    }

    #[tokio::test]
    async fn test_load_nonexistent_file() {
        let cache = PeerMetadataCache::new(PathBuf::from("/nonexistent/path/cache.bin"));
        let result = cache.load_from_disk().await.unwrap();
        assert!(!result);
    }

    #[tokio::test]
    async fn test_stats() {
        let cache = PeerMetadataCache::new(PathBuf::from("/tmp/test_cache.bin"));

        let peer1 = mock_peer(IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100)), [1u8; 48]);

        let mut tdx2 = mock_tdx_info();
        tdx2.mr_td = Bytes48::from([2u8; 48]);
        let peer2 = PeerMetadata::from_attestation(
            IpAddr::V4(Ipv4Addr::new(192, 168, 1, 101)),
            8444,
            8443,
            tdx2,
            DiscoverySource::GossipAdvertisement,
        );

        let mut tdx3 = mock_tdx_info();
        tdx3.mr_td = Bytes48::from([3u8; 48]);
        let peer3 = PeerMetadata::from_attestation(
            IpAddr::V4(Ipv4Addr::new(192, 168, 1, 102)),
            8444,
            8443,
            tdx3,
            DiscoverySource::MeasurementRegistry,
        );

        cache.record_peer(peer1.clone()).await;
        cache.record_peer(peer2.clone()).await;
        cache.record_peer(peer3.clone()).await;

        cache.update_trust_status(&peer1.node_key, true).await;
        cache.revoke_peer(&peer2.node_key, "test").await;

        let stats = cache.stats().await;
        assert_eq!(stats.total, 3);
        assert_eq!(stats.trusted, 1);
        assert_eq!(stats.revoked, 1);
        assert_eq!(stats.from_direct, 1);
        assert_eq!(stats.from_gossip, 1);
        assert_eq!(stats.from_registry, 1);
    }
}
