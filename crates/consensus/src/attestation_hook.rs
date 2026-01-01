//! Measurement registry client for TDX attestation verification.
//!
//! # Overview
//!
//! The measurement registry is an external service that maintains a whitelist of
//! trusted RTMR measurement hashes. Each namespace (e.g., "production", "staging")
//! has its own set of allowed measurements.
//!
//! ```text
//! GET /measurements/{namespace}/{hash} -> 200 OK (trusted) or 404 (not trusted)
//! GET /measurements/{namespace}        -> List all trusted hashes
//! GET /nodes?namespace={namespace}     -> Bootstrap node discovery
//! ```
//!
//! # Usage
//!
//! The [`MeasurementRegistryClient`] is used by:
//! - [`PeerAttestationManager`](crate::peer_manager::PeerAttestationManager) to verify peer measurements
//! - [`RaftCoordinator`](crate::raft_coordinator::RaftCoordinator) for bootstrap node discovery

use crate::error::{ConsensusError, ConsensusResult};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use tracing::debug;

/// HTTP client for the measurement registry service.
///
/// The registry maintains a whitelist of trusted RTMR measurement hashes.
/// Nodes must have measurements in the registry to join the cluster.
pub struct MeasurementRegistryClient {
    /// Registry base URL (e.g., "http://registry.example.com:9000")
    base_url: String,
    /// HTTP client with 30s timeout
    client: reqwest::Client,
}

/// Bootstrap node information from registry
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BootstrapNode {
    /// IP address
    pub ip_address: std::net::Ipv4Addr,
    /// RAFT port
    pub raft_port: u16,
    /// API port
    pub api_port: u16,
}

/// Node discovery response from registry
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NodeDiscoveryResponse {
    /// List of bootstrap nodes
    pub nodes: Vec<BootstrapNode>,
}

impl MeasurementRegistryClient {
    /// Create new registry client
    pub fn new(base_url: String) -> Self {
        Self {
            base_url,
            client: reqwest::Client::builder()
                .timeout(std::time::Duration::from_secs(30))
                .build()
                .unwrap(),
        }
    }

    /// Query if measurement is trusted
    pub async fn verify_measurement(
        &self,
        namespace: &str,
        measurement_hash: &str,
    ) -> ConsensusResult<bool> {
        let url = format!(
            "{}/measurements/{}/{}",
            self.base_url, namespace, measurement_hash
        );

        debug!("Querying measurement registry: {}", url);

        let response = self
            .client
            .get(&url)
            .send()
            .await
            .map_err(|e| {
                ConsensusError::MeasurementNotTrusted(format!(
                    "Failed to query measurement registry: {}",
                    e
                ))
            })?;

        if response.status().is_success() {
            Ok(true)
        } else if response.status() == reqwest::StatusCode::NOT_FOUND {
            Ok(false)
        } else {
            let status = response.status();
            let body = response.text().await.unwrap_or_default();
            Err(ConsensusError::MeasurementNotTrusted(format!(
                "Registry query failed with status {}: {}",
                status, body
            )))
        }
    }

    /// Get all measurements for namespace
    pub async fn get_measurements(
        &self,
        namespace: &str,
    ) -> ConsensusResult<Vec<HashMap<String, serde_json::Value>>> {
        let url = format!("{}/measurements/{}", self.base_url, namespace);

        let response = self
            .client
            .get(&url)
            .send()
            .await
            .map_err(|e| {
                ConsensusError::MeasurementNotTrusted(format!(
                    "Failed to get measurements: {}",
                    e
                ))
            })?;

        if !response.status().is_success() {
            return Err(ConsensusError::MeasurementNotTrusted(format!(
                "Failed to get measurements: status {}",
                response.status()
            )));
        }

        let measurements: Vec<HashMap<String, serde_json::Value>> = response
            .json()
            .await
            .map_err(|e| {
                ConsensusError::MeasurementNotTrusted(format!(
                    "Failed to parse measurements: {}",
                    e
                ))
            })?;

        Ok(measurements)
    }

    /// Get bootstrap nodes for namespace
    pub async fn get_nodes(&self, namespace: &str) -> ConsensusResult<Vec<BootstrapNode>> {
        let url = format!("{}/nodes?namespace={}", self.base_url, namespace);

        debug!("Querying bootstrap nodes: {}", url);

        let response = self
            .client
            .get(&url)
            .send()
            .await
            .map_err(|e| {
                ConsensusError::Other(format!(
                    "Failed to query bootstrap nodes: {}",
                    e
                ))
            })?;

        if response.status().is_success() {
            let discovery_response: NodeDiscoveryResponse = response
                .json()
                .await
                .map_err(|e| {
                    ConsensusError::Other(format!(
                        "Failed to parse node discovery response: {}",
                        e
                    ))
                })?;
            
            Ok(discovery_response.nodes)
        } else if response.status() == reqwest::StatusCode::NOT_FOUND {
            // No nodes registered yet - empty list
            Ok(vec![])
        } else {
            let status = response.status();
            let body = response.text().await.unwrap_or_default();
            Err(ConsensusError::Other(format!(
                "Node discovery query failed with status {}: {}",
                status, body
            )))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_measurement_registry_client_new() {
        let client = MeasurementRegistryClient::new("http://localhost:9000".to_string());
        assert_eq!(client.base_url, "http://localhost:9000");
    }

    #[test]
    fn test_bootstrap_node_serde() {
        let node = BootstrapNode {
            ip_address: "192.168.1.100".parse().unwrap(),
            raft_port: 8444,
            api_port: 8443,
        };

        let json = serde_json::to_string(&node).unwrap();
        let parsed: BootstrapNode = serde_json::from_str(&json).unwrap();
        
        assert_eq!(parsed.ip_address, node.ip_address);
        assert_eq!(parsed.raft_port, 8444);
        assert_eq!(parsed.api_port, 8443);
    }

    #[test]
    fn test_node_discovery_response_serde() {
        let response = NodeDiscoveryResponse {
            nodes: vec![
                BootstrapNode {
                    ip_address: "192.168.1.100".parse().unwrap(),
                    raft_port: 8444,
                    api_port: 8443,
                },
                BootstrapNode {
                    ip_address: "192.168.1.101".parse().unwrap(),
                    raft_port: 8444,
                    api_port: 8443,
                },
            ],
        };

        let json = serde_json::to_string(&response).unwrap();
        let parsed: NodeDiscoveryResponse = serde_json::from_str(&json).unwrap();
        
        assert_eq!(parsed.nodes.len(), 2);
    }
}
