//! Gossip protocol configuration.

/// Configuration for gossip protocol.
#[derive(Debug, Clone)]
pub struct GossipConfig {
    /// Whether gossip is enabled
    pub enabled: bool,

    /// How often to pull peer lists from random trusted peer (seconds)
    pub pull_interval_secs: u64,

    /// Maximum peers to return in peer list response
    pub max_peers_per_message: usize,

    /// Maximum age of advertisements to accept (hours)
    pub max_advertisement_age_hours: u64,
}

impl Default for GossipConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            pull_interval_secs: 300, // 5 minutes
            max_peers_per_message: 50,
            max_advertisement_age_hours: 24,
        }
    }
}
