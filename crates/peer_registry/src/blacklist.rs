//! IP blacklist for preventing repeated attestation attempts from malicious peers.
//!
//! When a peer fails attestation with a blacklist-worthy error (invalid signature,
//! nonce mismatch, malformed quote), their IP is blacklisted for a configurable
//! duration. This prevents DoS attacks via repeated attestation attempts.
//!
//! # Usage
//!
//! ```ignore
//! use peer_registry::IPBlacklist;
//! use std::time::Duration;
//!
//! let blacklist = IPBlacklist::new(Duration::from_secs(86400)); // 24 hours
//!
//! // After failed attestation
//! blacklist.add("192.168.1.100".parse().unwrap(), "attestation_failed");
//!
//! // Before attempting attestation
//! if blacklist.is_blacklisted("192.168.1.100".parse().unwrap()) {
//!     // Skip this peer
//! }
//! ```

use crate::types::BlacklistReason;
use std::collections::HashMap;
use std::net::IpAddr;
use std::sync::RwLock;
use std::time::{Duration, Instant};
use tracing::{debug, warn};

/// Entry in the blacklist with metadata.
#[derive(Debug, Clone)]
struct BlacklistEntry {
    /// When the IP was blacklisted
    added_at: Instant,
    /// Why the IP was blacklisted
    reason: String,
}

/// Thread-safe IP blacklist with automatic expiration.
///
/// # Thread Safety
///
/// Uses `std::sync::RwLock` for maximum compatibility and performance.
/// Read operations (checking if blacklisted) are non-blocking when there
/// are no writers.
///
/// # Expiration
///
/// Entries expire automatically based on the configured `ban_duration`.
/// Call [`cleanup_expired`](Self::cleanup_expired) periodically to remove
/// expired entries from memory.
pub struct IPBlacklist {
    /// Map of blacklisted IPs to their entries
    entries: RwLock<HashMap<IpAddr, BlacklistEntry>>,
    /// Duration for which IPs remain blacklisted
    ban_duration: Duration,
}

impl IPBlacklist {
    /// Create a new blacklist with the specified ban duration.
    ///
    /// # Arguments
    ///
    /// * `ban_duration` - How long IPs remain blacklisted (typically 24 hours)
    #[must_use]
    pub fn new(ban_duration: Duration) -> Self {
        Self {
            entries: RwLock::new(HashMap::new()),
            ban_duration,
        }
    }

    /// Check if an IP is currently blacklisted.
    ///
    /// Returns `false` if the IP is not in the blacklist or if its ban has expired.
    ///
    /// # Panics
    ///
    /// Panics if the internal lock is poisoned. This indicates a critical
    /// failure in another thread and the process should terminate.
    #[must_use]
    pub fn is_blacklisted(&self, ip: IpAddr) -> bool {
        let entries = self
            .entries
            .read()
            .expect("IPBlacklist lock poisoned - critical failure");

        if let Some(entry) = entries.get(&ip) {
            // Check if ban has expired
            if entry.added_at.elapsed() < self.ban_duration {
                return true;
            }
        }
        false
    }

    /// Add an IP to the blacklist.
    ///
    /// If the IP is already blacklisted, the entry is updated with the new
    /// reason and the ban timer is reset.
    ///
    /// # Arguments
    ///
    /// * `ip` - The IP address to blacklist
    /// * `reason` - Human-readable reason for blacklisting
    ///
    /// # Panics
    ///
    /// Panics if the internal lock is poisoned.
    pub fn add(&self, ip: IpAddr, reason: impl Into<String>) {
        let reason = reason.into();
        let mut entries = self
            .entries
            .write()
            .expect("IPBlacklist lock poisoned - critical failure");

        entries.insert(
            ip,
            BlacklistEntry {
                added_at: Instant::now(),
                reason: reason.clone(),
            },
        );

        warn!(
            ip = %ip,
            reason = %reason,
            duration_hours = self.ban_duration.as_secs() / 3600,
            "IP blacklisted"
        );
    }

    /// Add an IP to the blacklist with a structured reason.
    ///
    /// # Arguments
    ///
    /// * `ip` - The IP address to blacklist
    /// * `reason` - Structured reason for blacklisting
    pub fn add_with_reason(&self, ip: IpAddr, reason: BlacklistReason) {
        self.add(ip, reason.to_string());
    }

    /// Remove expired entries from the blacklist.
    ///
    /// Call this periodically (e.g., every hour) to prevent memory growth
    /// from accumulated expired entries.
    ///
    /// # Returns
    ///
    /// The number of entries removed.
    ///
    /// # Panics
    ///
    /// Panics if the internal lock is poisoned.
    pub fn cleanup_expired(&self) -> usize {
        let mut entries = self
            .entries
            .write()
            .expect("IPBlacklist lock poisoned - critical failure");

        let before_count = entries.len();

        entries.retain(|_, entry| entry.added_at.elapsed() < self.ban_duration);

        let removed = before_count - entries.len();
        if removed > 0 {
            debug!(removed = removed, "Cleaned up expired blacklist entries");
        }

        removed
    }

    /// Get the count of currently blacklisted IPs (non-expired).
    ///
    /// # Panics
    ///
    /// Panics if the internal lock is poisoned.
    #[must_use]
    pub fn count(&self) -> usize {
        let entries = self
            .entries
            .read()
            .expect("IPBlacklist lock poisoned - critical failure");

        entries
            .iter()
            .filter(|(_, entry)| entry.added_at.elapsed() < self.ban_duration)
            .count()
    }

    /// Get all blacklisted IPs with their reasons and time remaining.
    ///
    /// # Returns
    ///
    /// A vector of tuples: (IP, reason, time_remaining)
    ///
    /// # Panics
    ///
    /// Panics if the internal lock is poisoned.
    #[must_use]
    pub fn get_all(&self) -> Vec<(IpAddr, String, Duration)> {
        let entries = self
            .entries
            .read()
            .expect("IPBlacklist lock poisoned - critical failure");

        entries
            .iter()
            .filter_map(|(ip, entry)| {
                let elapsed = entry.added_at.elapsed();
                if elapsed < self.ban_duration {
                    let remaining = self.ban_duration - elapsed;
                    Some((*ip, entry.reason.clone(), remaining))
                } else {
                    None
                }
            })
            .collect()
    }

    /// Remove an IP from the blacklist (manual unban).
    ///
    /// # Returns
    ///
    /// `true` if the IP was in the blacklist and was removed.
    ///
    /// # Panics
    ///
    /// Panics if the internal lock is poisoned.
    pub fn remove(&self, ip: IpAddr) -> bool {
        let mut entries = self
            .entries
            .write()
            .expect("IPBlacklist lock poisoned - critical failure");

        entries.remove(&ip).is_some()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::Ipv4Addr;

    #[test]
    fn test_new_blacklist() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        assert_eq!(blacklist.count(), 0);
    }

    #[test]
    fn test_add_and_check() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));

        blacklist.add(ip, "test reason");

        assert!(blacklist.is_blacklisted(ip));
        assert_eq!(blacklist.count(), 1);
    }

    #[test]
    fn test_not_blacklisted() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));

        assert!(!blacklist.is_blacklisted(ip));
    }

    #[test]
    fn test_expiration() {
        let blacklist = IPBlacklist::new(Duration::from_millis(50));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));

        blacklist.add(ip, "test");
        assert!(blacklist.is_blacklisted(ip));

        // Wait for expiration
        std::thread::sleep(Duration::from_millis(100));
        assert!(!blacklist.is_blacklisted(ip));
    }

    #[test]
    fn test_cleanup() {
        let blacklist = IPBlacklist::new(Duration::from_millis(50));
        let ip1 = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));
        let ip2 = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 101));

        blacklist.add(ip1, "test1");
        blacklist.add(ip2, "test2");
        assert_eq!(blacklist.count(), 2);

        // Wait for expiration
        std::thread::sleep(Duration::from_millis(100));

        let removed = blacklist.cleanup_expired();
        assert_eq!(removed, 2);
        assert_eq!(blacklist.count(), 0);
    }

    #[test]
    fn test_get_all() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));

        blacklist.add(ip, "test reason");

        let all = blacklist.get_all();
        assert_eq!(all.len(), 1);
        assert_eq!(all[0].0, ip);
        assert_eq!(all[0].1, "test reason");
    }

    #[test]
    fn test_remove() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));

        blacklist.add(ip, "test");
        assert!(blacklist.is_blacklisted(ip));

        assert!(blacklist.remove(ip));
        assert!(!blacklist.is_blacklisted(ip));

        // Removing non-existent should return false
        assert!(!blacklist.remove(ip));
    }

    #[test]
    fn test_add_with_reason() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));

        blacklist.add_with_reason(ip, BlacklistReason::AttestationFailed);

        let all = blacklist.get_all();
        assert_eq!(all[0].1, "attestation_failed");
    }

    #[test]
    fn test_multiple_ips() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        let ip1 = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));
        let ip2 = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 101));
        let ip3 = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 102));

        blacklist.add(ip1, "reason1");
        blacklist.add(ip2, "reason2");
        blacklist.add(ip3, "reason3");

        assert!(blacklist.is_blacklisted(ip1));
        assert!(blacklist.is_blacklisted(ip2));
        assert!(blacklist.is_blacklisted(ip3));
        assert_eq!(blacklist.count(), 3);
    }

    #[test]
    fn test_update_existing() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));

        blacklist.add(ip, "reason1");
        blacklist.add(ip, "reason2");

        assert_eq!(blacklist.count(), 1);
        let all = blacklist.get_all();
        assert_eq!(all[0].1, "reason2");
    }
}
