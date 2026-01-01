//! Trusted peer registry - the authoritative source for guardian cluster membership.
//!
//! # Security Architecture
//!
//! The [`TrustedPeerRegistry`] is the **sole authority** for cluster membership.
//! A node can only participate in RAFT consensus if its `NodeId` is in this registry.
//!
//! ```text
//!                    ┌─────────────────────┐
//!                    │  TrustedPeerRegistry │
//!                    │    (global singleton)│
//!                    └──────────┬──────────┘
//!                               │
//!            ┌──────────────────┼──────────────────┐
//!            │                  │                  │
//!            ▼                  ▼                  ▼
//!     ┌────────────┐    ┌────────────┐    ┌────────────┐
//!     │   Router   │    │  RaftNode  │    │  PeerGossip│
//!     │ (RPC gate) │    │ (join req) │    │ (advertise)│
//!     └────────────┘    └────────────┘    └────────────┘
//! ```
//!
//! # Singleton Pattern
//!
//! This module enforces that exactly ONE `TrustedPeerRegistry` exists per process.
//! Use [`TrustedPeerRegistry::init()`] at startup, then [`TrustedPeerRegistry::get()`]
//! everywhere else.
//!
//! # Thread Safety
//!
//! The registry uses `RwLock<BTreeSet>` for concurrent access from multiple async tasks.
//! All methods are `async` and acquire appropriate locks.
//!
//! # Persistence
//!
//! The registry is **not persisted** - it's rebuilt on each boot via mutual attestation
//! during cluster formation. This is intentional: trust is based on live attestation,
//! not cached state that could become stale.

use peer_registry::types::NodeId;
use std::collections::BTreeSet;
use std::sync::OnceLock;
use tokio::sync::RwLock;
use tracing::info;

/// Global singleton instance
static INSTANCE: OnceLock<TrustedPeerRegistry> = OnceLock::new();

/// Global registry of attested peer node IDs - the **single source of truth** for
/// guardian cluster membership authorization.
///
/// # Singleton Pattern
///
/// This struct is a **global singleton**. There is exactly ONE instance per process.
///
/// ```rust,ignore
/// use bootstrap::TrustedPeerRegistry;
///
/// // At startup (once):
/// TrustedPeerRegistry::init();
///
/// // Everywhere else:
/// let registry = TrustedPeerRegistry::get();
/// registry.mark_trusted(123).await;
/// ```
///
/// Attempting to call `init()` twice will panic. This prevents accidental creation
/// of multiple registries which would be a critical security bug.
///
/// # Security Model
///
/// This registry gates all inter-node communication in the guardian cluster:
///
/// - **Router**: Blocks RPC to any node not in this registry
/// - **RaftNode**: Rejects join requests from untrusted nodes  
/// - **PeerGossipManager**: Only advertises to trusted peers
///
/// A node is added to this registry **only** after successful TDX attestation
/// verification. Trust can be revoked at any time, immediately blocking all
/// communication with that node.
///
/// # Usage Pattern
///
/// ```text
/// ┌─────────────────────────────────────────────────────────────────────┐
/// │                         Guardian Process                            │
/// │                                                                     │
/// │   main():                                                           │
/// │       TrustedPeerRegistry::init()    ◄── Creates singleton          │
/// │                                                                     │
/// │   All components use:                                               │
/// │       TrustedPeerRegistry::get()     ◄── Returns &'static ref       │
/// │                                                                     │
/// │   ┌──────────┐    ┌──────────┐    ┌──────────┐                     │
/// │   │  Router  │    │Attestation│   │  Gossip  │                     │
/// │   │  ::get() │    │  ::get()  │   │  ::get() │                     │
/// │   └────┬─────┘    └─────┬─────┘   └────┬─────┘                     │
/// │        │                │              │                            │
/// │        └────────────────┼──────────────┘                            │
/// │                         ▼                                           │
/// │              ┌─────────────────────┐                                │
/// │              │  RwLock<BTreeSet>   │  ◄── Single shared instance   │
/// │              └─────────────────────┘                                │
/// └─────────────────────────────────────────────────────────────────────┘
/// ```
///
/// # Concurrency Guarantees
///
/// - **Multiple readers**: Many tasks can call `is_trusted()` concurrently
/// - **Single writer**: `mark_trusted()` and `revoke_trust()` acquire exclusive lock
/// - **No stale reads**: Writers block until all readers finish, readers see latest state
/// - **No deadlocks**: All locks are short-lived (no async operations while holding lock)
///
/// # Performance Characteristics
///
/// - `get()`: O(1) - returns static reference, no allocation
/// - `is_trusted()`: O(log n) - BTreeSet lookup + read lock acquisition
/// - `mark_trusted()`: O(log n) - BTreeSet insert + write lock acquisition
/// - `revoke_trust()`: O(log n) - BTreeSet remove + write lock acquisition
///
/// For a cluster of ~100 nodes, each operation takes <1μs excluding lock contention.
pub struct TrustedPeerRegistry {
    trusted_nodes: RwLock<BTreeSet<NodeId>>,
}

impl TrustedPeerRegistry {
    /// Initialize the global singleton registry.
    ///
    /// # Panics
    ///
    /// Panics if called more than once. This is intentional - creating multiple
    /// registries would be a critical security bug.
    ///
    /// # Example
    ///
    /// ```rust,ignore
    /// // In main(), at startup:
    /// TrustedPeerRegistry::init();
    /// ```
    pub fn init() {
        let created = INSTANCE.set(Self {
            trusted_nodes: RwLock::new(BTreeSet::new()),
        });

        if created.is_err() {
            panic!(
                "BUG: TrustedPeerRegistry::init() called more than once!\n\
                 The registry must be initialized exactly once at startup.\n\
                 Use TrustedPeerRegistry::get() to access the singleton."
            );
        }

        info!("TrustedPeerRegistry initialized");
    }

    /// Get the global singleton registry.
    ///
    /// # Panics
    ///
    /// Panics if `init()` was not called first. This ensures the registry is
    /// properly initialized before any security-critical operations.
    ///
    /// # Example
    ///
    /// ```rust,ignore
    /// let registry = TrustedPeerRegistry::get();
    /// if registry.is_trusted(node_id).await {
    ///     // Allow RPC
    /// }
    /// ```
    pub fn get() -> &'static Self {
        INSTANCE.get().expect(
            "BUG: TrustedPeerRegistry::get() called before init()!\n\
             Call TrustedPeerRegistry::init() at startup before accessing the registry."
        )
    }

    /// Initialize if not already initialized, then return reference.
    ///
    /// This is useful for tests where multiple tests may try to initialize
    /// the singleton. Unlike `init()`, this will not panic if already initialized.
    ///
    /// # Note
    ///
    /// In production code, prefer `init()` + `get()` to catch accidental
    /// double-initialization bugs. Use this only in test code.
    ///
    /// # Availability
    ///
    /// This function is only available when the `test-utils` feature is enabled
    /// or in test builds.
    #[cfg(any(test, feature = "test-utils"))]
    pub fn init_or_get() -> &'static Self {
        INSTANCE.get_or_init(|| Self {
            trusted_nodes: RwLock::new(BTreeSet::new()),
        })
    }

    /// Mark a node as trusted.
    ///
    /// Called after successful TDX attestation verification.
    /// Idempotent - calling multiple times for same node_id is safe.
    pub async fn mark_trusted(&self, node_id: NodeId) {
        let mut trusted = self.trusted_nodes.write().await;
        if trusted.insert(node_id) {
            info!(node_id = node_id, "Peer marked as trusted");
        }
    }

    /// Check if a node is trusted.
    pub async fn is_trusted(&self, node_id: NodeId) -> bool {
        self.trusted_nodes.read().await.contains(&node_id)
    }

    /// Get the count of trusted peers.
    pub async fn trusted_count(&self) -> usize {
        self.trusted_nodes.read().await.len()
    }

    /// Get all trusted node IDs.
    pub async fn get_trusted_nodes(&self) -> Vec<NodeId> {
        self.trusted_nodes.read().await.iter().copied().collect()
    }

    /// Revoke trust from a node.
    ///
    /// Called when a peer's measurement is revoked or on security events.
    pub async fn revoke_trust(&self, node_id: NodeId) {
        let mut trusted = self.trusted_nodes.write().await;
        if trusted.remove(&node_id) {
            info!(node_id = node_id, "Peer trust revoked");
        }
    }

    /// Clear all trusted peers.
    ///
    /// Typically called during shutdown or cluster reset.
    pub async fn clear(&self) {
        let mut trusted = self.trusted_nodes.write().await;
        let count = trusted.len();
        trusted.clear();
        info!(count = count, "Cleared all trusted peers");
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serial_test::serial;

    // ========================================================================
    // Singleton Tests (must run serially - they share global state)
    // ========================================================================
    //
    // These tests use the real TrustedPeerRegistry singleton.
    // They are marked #[serial] to ensure they don't run concurrently.
    // Each test calls clear() at the start to reset state from previous tests.

    /// Helper to get a clean singleton for testing
    async fn get_clean_registry() -> &'static TrustedPeerRegistry {
        let registry = TrustedPeerRegistry::init_or_get();
        registry.clear().await;
        registry
    }

    #[tokio::test]
    #[serial]
    async fn test_singleton_init_or_get() {
        let registry = get_clean_registry().await;
        assert_eq!(registry.trusted_count().await, 0);

        // Calling again should return the same instance
        let registry2 = TrustedPeerRegistry::init_or_get();
        assert_eq!(registry2.trusted_count().await, 0);
    }

    #[tokio::test]
    #[serial]
    async fn test_mark_trusted() {
        let registry = get_clean_registry().await;
        registry.mark_trusted(1).await;
        assert!(registry.is_trusted(1).await);
        assert_eq!(registry.trusted_count().await, 1);
    }

    #[tokio::test]
    #[serial]
    async fn test_is_not_trusted() {
        let registry = get_clean_registry().await;
        assert!(!registry.is_trusted(999).await);
    }

    #[tokio::test]
    #[serial]
    async fn test_revoke_trust() {
        let registry = get_clean_registry().await;
        registry.mark_trusted(1).await;
        assert!(registry.is_trusted(1).await);

        registry.revoke_trust(1).await;
        assert!(!registry.is_trusted(1).await);
    }

    #[tokio::test]
    #[serial]
    async fn test_get_trusted_nodes() {
        let registry = get_clean_registry().await;
        registry.mark_trusted(1).await;
        registry.mark_trusted(2).await;
        registry.mark_trusted(3).await;

        let trusted = registry.get_trusted_nodes().await;
        assert_eq!(trusted.len(), 3);
        assert!(trusted.contains(&1));
        assert!(trusted.contains(&2));
        assert!(trusted.contains(&3));
    }

    #[tokio::test]
    #[serial]
    async fn test_duplicate_mark_trusted() {
        let registry = get_clean_registry().await;
        registry.mark_trusted(1).await;
        registry.mark_trusted(1).await;
        assert_eq!(registry.trusted_count().await, 1);
    }

    #[tokio::test]
    #[serial]
    async fn test_clear_registry() {
        let registry = get_clean_registry().await;
        registry.mark_trusted(1).await;
        registry.mark_trusted(2).await;
        registry.mark_trusted(3).await;
        assert_eq!(registry.trusted_count().await, 3);

        registry.clear().await;
        assert_eq!(registry.trusted_count().await, 0);
        assert!(!registry.is_trusted(1).await);
    }

    #[tokio::test]
    #[serial]
    async fn test_revoke_nonexistent_does_not_panic() {
        let registry = get_clean_registry().await;
        // Should not panic
        registry.revoke_trust(999).await;
        assert_eq!(registry.trusted_count().await, 0);
    }

    #[tokio::test]
    #[serial]
    async fn test_concurrent_modifications() {
        let registry = get_clean_registry().await;

        // Spawn multiple tasks that modify the registry concurrently
        let mut handles = vec![];
        for i in 0..10 {
            handles.push(tokio::spawn(async move {
                TrustedPeerRegistry::get().mark_trusted(i).await;
            }));
        }

        // Wait for all tasks
        for h in handles {
            h.await.unwrap();
        }

        // All should be trusted
        assert_eq!(registry.trusted_count().await, 10);
    }

    #[tokio::test]
    #[serial]
    async fn test_concurrent_read_write() {
        let registry = get_clean_registry().await;
        registry.mark_trusted(1).await;

        // Spawn writers concurrently
        let mut write_handles = vec![];
        for i in 2..10 {
            write_handles.push(tokio::spawn(async move {
                TrustedPeerRegistry::get().mark_trusted(i).await;
            }));
        }

        // Spawn readers concurrently
        let mut read_handles = vec![];
        for _ in 0..10 {
            read_handles.push(tokio::spawn(async move {
                TrustedPeerRegistry::get().is_trusted(1).await
            }));
        }

        // Wait for all tasks
        for h in write_handles {
            h.await.unwrap();
        }
        for h in read_handles {
            let result = h.await.unwrap();
            // Node 1 should always be trusted (was added before spawning)
            assert!(result);
        }

        // Original node should still be trusted
        assert!(registry.is_trusted(1).await);
        // All new nodes should be trusted
        assert_eq!(registry.trusted_count().await, 9); // 1 + (2..10)
    }

    #[tokio::test]
    #[serial]
    async fn test_get_returns_static_reference() {
        let _ = get_clean_registry().await;

        // Multiple calls should return the same reference
        let r1 = TrustedPeerRegistry::get();
        let r2 = TrustedPeerRegistry::get();

        // Same pointer
        assert!(std::ptr::eq(r1, r2));
    }
}
