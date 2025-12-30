//! IP Blacklist for preventing malicious peers from overwhelming the system
//!
//! When a peer fails attestation, their IP is blacklisted for 24 hours.
//! This prevents repeated attestation attempts from malicious actors.

use std::collections::HashMap;
use std::net::IpAddr;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::sync::RwLock;
use tracing::{debug, warn};

/// IP Blacklist for tracking failed attestations
#[derive(Clone)]
pub struct IPBlacklist {
    /// Map of blacklisted IPs -> (reason, blacklisted_at)
    blacklisted: Arc<RwLock<HashMap<IpAddr, (String, Instant)>>>,
    /// How long IPs stay blacklisted (default: 24 hours)
    ban_duration: Duration,
}

impl IPBlacklist {
    /// Create new IP blacklist with specified ban duration
    pub fn new(ban_duration: Duration) -> Self {
        Self {
            blacklisted: Arc::new(RwLock::new(HashMap::new())),
            ban_duration,
        }
    }

    /// Check if IP is currently blacklisted
    pub async fn is_blacklisted(&self, ip: IpAddr) -> bool {
        let blacklisted = self.blacklisted.read().await;
        if let Some((_, blacklisted_at)) = blacklisted.get(&ip) {
            // Check if ban has expired
            if blacklisted_at.elapsed() < self.ban_duration {
                return true;
            }
        }
        false
    }

    /// Add IP to blacklist
    pub async fn blacklist(&self, ip: IpAddr, reason: String) {
        let mut blacklisted = self.blacklisted.write().await;
        blacklisted.insert(ip, (reason.clone(), Instant::now()));
        
        warn!(
            ip = %ip,
            reason = %reason,
            duration_hours = self.ban_duration.as_secs() / 3600,
            "IP blacklisted"
        );
        
        // Update metrics
        crate::metrics::IP_BLACKLIST_ADDITIONS
            .with_label_values(&[&reason])
            .inc();
    }

    /// Clean up expired blacklist entries (call periodically)
    pub async fn cleanup_expired(&self) {
        let mut blacklisted = self.blacklisted.write().await;
        let before_count = blacklisted.len();
        
        blacklisted.retain(|_, (_, blacklisted_at)| {
            blacklisted_at.elapsed() < self.ban_duration
        });
        
        let removed = before_count - blacklisted.len();
        if removed > 0 {
            debug!(removed = removed, "Cleaned up expired blacklist entries");
        }
        
        // Update metrics
        crate::metrics::IP_BLACKLIST_SIZE.set(blacklisted.len() as i64);
    }

    /// Get count of currently blacklisted IPs (non-expired)
    pub async fn count(&self) -> usize {
        let blacklisted = self.blacklisted.read().await;
        blacklisted
            .iter()
            .filter(|(_, (_, blacklisted_at))| blacklisted_at.elapsed() < self.ban_duration)
            .count()
    }

    /// Get all blacklisted IPs with their reasons (for debugging)
    pub async fn get_all(&self) -> Vec<(IpAddr, String, Duration)> {
        let blacklisted = self.blacklisted.read().await;
        blacklisted
            .iter()
            .filter(|(_, (_, blacklisted_at))| blacklisted_at.elapsed() < self.ban_duration)
            .map(|(ip, (reason, blacklisted_at))| {
                (*ip, reason.clone(), blacklisted_at.elapsed())
            })
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::Ipv4Addr;

    #[tokio::test]
    async fn test_blacklist_new() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        assert_eq!(blacklist.count().await, 0);
    }

    #[tokio::test]
    async fn test_blacklist_add_and_check() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));
        
        blacklist.blacklist(ip, "test reason".to_string()).await;
        assert!(blacklist.is_blacklisted(ip).await);
        assert_eq!(blacklist.count().await, 1);
    }

    #[tokio::test]
    async fn test_blacklist_not_blacklisted() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));
        
        assert!(!blacklist.is_blacklisted(ip).await);
    }

    #[tokio::test]
    async fn test_blacklist_expiration() {
        let blacklist = IPBlacklist::new(Duration::from_millis(100));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));
        
        blacklist.blacklist(ip, "test".to_string()).await;
        assert!(blacklist.is_blacklisted(ip).await);
        
        // Wait for expiration
        tokio::time::sleep(Duration::from_millis(150)).await;
        assert!(!blacklist.is_blacklisted(ip).await);
    }

    #[tokio::test]
    async fn test_blacklist_cleanup() {
        let blacklist = IPBlacklist::new(Duration::from_millis(100));
        let ip1 = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));
        let ip2 = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 101));
        
        blacklist.blacklist(ip1, "test1".to_string()).await;
        blacklist.blacklist(ip2, "test2".to_string()).await;
        assert_eq!(blacklist.count().await, 2);
        
        // Wait for expiration
        tokio::time::sleep(Duration::from_millis(150)).await;
        
        // Cleanup
        blacklist.cleanup_expired().await;
        assert_eq!(blacklist.count().await, 0);
    }

    #[tokio::test]
    async fn test_blacklist_get_all() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        let ip = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));
        
        blacklist.blacklist(ip, "test reason".to_string()).await;
        
        let all = blacklist.get_all().await;
        assert_eq!(all.len(), 1);
        assert_eq!(all[0].0, ip);
        assert_eq!(all[0].1, "test reason");
    }

    #[tokio::test]
    async fn test_blacklist_multiple_ips() {
        let blacklist = IPBlacklist::new(Duration::from_secs(3600));
        let ip1 = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 100));
        let ip2 = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 101));
        let ip3 = IpAddr::V4(Ipv4Addr::new(192, 168, 1, 102));
        
        blacklist.blacklist(ip1, "reason1".to_string()).await;
        blacklist.blacklist(ip2, "reason2".to_string()).await;
        blacklist.blacklist(ip3, "reason3".to_string()).await;
        
        assert!(blacklist.is_blacklisted(ip1).await);
        assert!(blacklist.is_blacklisted(ip2).await);
        assert!(blacklist.is_blacklisted(ip3).await);
        assert_eq!(blacklist.count().await, 3);
    }
}
