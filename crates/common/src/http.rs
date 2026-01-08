//! HTTP client utilities.
//!
//! Provides pre-configured HTTP clients to reduce boilerplate across crates.

use std::time::Duration;

/// Create a pre-configured HTTP client with the specified timeout.
///
/// # Arguments
///
/// * `timeout_secs` - Request timeout in seconds
///
/// # Panics
///
/// Panics if the HTTP client cannot be created (should not happen in practice).
#[must_use]
pub fn create_client(timeout_secs: u64) -> reqwest::Client {
    reqwest::Client::builder()
        .timeout(Duration::from_secs(timeout_secs))
        .pool_max_idle_per_host(10)
        .build()
        .expect("Failed to create HTTP client")
}

/// Create a pre-configured HTTP client with separate connect and request timeouts.
///
/// # Arguments
///
/// * `timeout_secs` - Overall request timeout in seconds
/// * `connect_timeout_secs` - Connection timeout in seconds
///
/// # Panics
///
/// Panics if the HTTP client cannot be created (should not happen in practice).
#[must_use]
pub fn create_client_with_connect_timeout(
    timeout_secs: u64,
    connect_timeout_secs: u64,
) -> reqwest::Client {
    reqwest::Client::builder()
        .timeout(Duration::from_secs(timeout_secs))
        .connect_timeout(Duration::from_secs(connect_timeout_secs))
        .pool_max_idle_per_host(10)
        .build()
        .expect("Failed to create HTTP client")
}
