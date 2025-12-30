//! Attestation verification hook for RAFT node admission
//!
//! This module implements the critical security function of verifying
//! TDX attestations before admitting nodes to the RAFT cluster.

use crate::error::{ConsensusError, ConsensusResult};
use crate::types::JoinRequest;
use attestation::{RtmrState, TdxAttestation, VerificationPolicy};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use tracing::{debug, error, info};

/// Measurement registry client for querying trusted measurements
pub struct MeasurementRegistryClient {
    /// Registry base URL
    base_url: String,
    /// HTTP client
    client: reqwest::Client,
}

/// Response from measurement registry verification
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MeasurementVerificationResponse {
    /// Whether measurement is verified
    pub verified: bool,
    /// Reason if not verified
    pub reason: Option<String>,
    /// Measurement hash
    pub measurement_hash: String,
    /// Verification timestamp
    pub verified_at: Option<String>,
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

/// Attestation verifier for join requests
pub struct AttestationJoinHook {
    /// Measurement registry client
    registry: MeasurementRegistryClient,
    /// Measurement namespace for cluster
    namespace: String,
    /// Verification policy
    policy: VerificationPolicy,
}

impl AttestationJoinHook {
    /// Create new attestation join hook
    pub fn new(registry_url: String, namespace: String) -> Self {
        Self {
            registry: MeasurementRegistryClient::new(registry_url),
            namespace,
            policy: VerificationPolicy::default(),
        }
    }

    /// Initialize verifier (no longer async - policy is created synchronously)
    pub async fn init(&mut self) -> ConsensusResult<()> {
        // Verification is now synchronous, nothing to initialize
        Ok(())
    }

    /// Verify join request
    ///
    /// This is the **critical security function** that determines if a node
    /// can join the cluster. It performs:
    /// 1. TDX quote signature verification (DCAP)
    /// 2. RTMR measurement extraction
    /// 3. Measurement registry lookup (whitelist check)
    /// 4. Nonce binding verification (replay protection)
    ///
    /// Returns Ok(()) if node should be admitted, Err otherwise.
    pub async fn verify_join_request(
        &self,
        request: &JoinRequest,
        expected_nonce: &[u8],
    ) -> ConsensusResult<()> {
        use std::time::Instant;
        use crate::metrics::{
            MEASUREMENT_REGISTRY_QUERIES, JOIN_REQUESTS_TOTAL,
        };
        
        info!("Verifying join request from node {}", request.node_id);
        let start_time = Instant::now();

        // 1. Verify attestation using built-in verification
        let verification_result = request.attestation
            .verify(&self.policy)
            .map_err(|e| {
                let duration_ms = start_time.elapsed().as_secs_f64() * 1000.0;
                JOIN_REQUESTS_TOTAL
                    .with_label_values(&["attestation_failed"])
                    .inc();
                
                error!(
                    node_id = request.node_id,
                    duration_ms = duration_ms,
                    "Attestation verification failed: {}", e
                );
                
                ConsensusError::AttestationFailed(format!("Quote verification failed: {}", e))
            })?;

        if !verification_result.verified {
            let duration_ms = start_time.elapsed().as_secs_f64() * 1000.0;
            JOIN_REQUESTS_TOTAL
                .with_label_values(&["attestation_failed"])
                .inc();
            
            error!(
                node_id = request.node_id,
                duration_ms = duration_ms,
                "Attestation verification failed: {}",
                verification_result.error.as_ref().unwrap_or(&"Unknown error".to_string())
            );
            
            return Err(ConsensusError::AttestationFailed(
                verification_result
                    .error
                    .unwrap_or_else(|| "Unknown error".to_string()),
            ));
        }

        info!(
            node_id = request.node_id,
            "TDX quote verified"
        );

        // 2. Extract RTMR measurements
        let rtmr_state = &request.attestation.rtmr_state;
        let measurement_hash = Self::compute_measurement_hash(rtmr_state);

        debug!(
            node_id = request.node_id,
            measurement_hash = %measurement_hash,
            "Computed measurement hash"
        );

        // 3. Query measurement registry
        let is_trusted = self
            .registry
            .verify_measurement(&self.namespace, &measurement_hash)
            .await
            .map_err(|e| {
                MEASUREMENT_REGISTRY_QUERIES
                    .with_label_values(&["error"])
                    .inc();
                e
            })?;

        if !is_trusted {
            MEASUREMENT_REGISTRY_QUERIES
                .with_label_values(&["not_found"])
                .inc();
            JOIN_REQUESTS_TOTAL
                .with_label_values(&["measurement_untrusted"])
                .inc();
            
            error!(
                node_id = request.node_id,
                namespace = %self.namespace,
                "Measurement {} not in registry", measurement_hash
            );
            
            return Err(ConsensusError::MeasurementNotTrusted(format!(
                "Measurement hash {} not found in registry namespace '{}'",
                measurement_hash, self.namespace
            )));
        }

        MEASUREMENT_REGISTRY_QUERIES
            .with_label_values(&["trusted"])
            .inc();

        info!(
            node_id = request.node_id,
            namespace = %self.namespace,
            "Measurements verified against registry"
        );

        // 4. Verify nonce binding (prevent replay attacks)
        self.verify_nonce_binding(&request.attestation, expected_nonce, &request.nonce)
            .map_err(|e| {
                JOIN_REQUESTS_TOTAL
                    .with_label_values(&["invalid_nonce"])
                    .inc();
                
                error!(
                    node_id = request.node_id,
                    "Nonce binding verification failed: {}", e
                );
                
                e
            })?;

        let duration_ms = start_time.elapsed().as_secs_f64() * 1000.0;
        JOIN_REQUESTS_TOTAL
            .with_label_values(&["success"])
            .inc();

        info!(
            node_id = request.node_id,
            duration_ms = duration_ms,
            "Node admission approved"
        );
        
        Ok(())
    }

    /// Compute measurement hash from RTMR state
    ///
    /// This creates a unique identifier for a set of measurements
    /// that can be looked up in the registry.
    fn compute_measurement_hash(rtmr_state: &RtmrState) -> String {
        let mut hasher = Sha256::new();
        
        // Hash all RTMR values in order
        hasher.update(&rtmr_state.rtmr0);
        hasher.update(&rtmr_state.rtmr1);
        hasher.update(&rtmr_state.rtmr2);
        hasher.update(&rtmr_state.rtmr3);

        let result = hasher.finalize();
        hex::encode(result)
    }

    /// Verify nonce is properly bound to attestation
    ///
    /// This prevents replay attacks by ensuring the attestation
    /// was generated specifically for this join request.
    fn verify_nonce_binding(
        &self,
        attestation: &TdxAttestation,
        expected_nonce: &[u8],
        provided_nonce: &[u8],
    ) -> ConsensusResult<()> {
        // Verify the nonce matches what we expect
        if provided_nonce != expected_nonce {
            return Err(ConsensusError::InvalidJoinRequest(
                "Nonce mismatch".to_string(),
            ));
        }

        // Verify the nonce is bound to the report_data
        // In TDX, the report_data (64 bytes) is user-provided data that gets
        // cryptographically bound to the attestation. The attester should have
        // placed the nonce in the first bytes of report_data.
        let report_data = &attestation.report_data;
        
        if report_data.len() < expected_nonce.len() {
            return Err(ConsensusError::InvalidJoinRequest(format!(
                "report_data too short: {} < {}",
                report_data.len(),
                expected_nonce.len()
            )));
        }

        // Verify the nonce is embedded in the first bytes of report_data
        // This prevents replay attacks: the attester must have had the nonce
        // at attestation generation time
        if &report_data[..expected_nonce.len()] != expected_nonce {
            return Err(ConsensusError::InvalidJoinRequest(
                "Nonce not properly bound to attestation report_data".to_string(),
            ));
        }

        debug!("Nonce binding verified: nonce found in report_data");
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_compute_measurement_hash() {
        let rtmr_state = RtmrState {
            rtmr0: [0u8; 48],
            rtmr1: [1u8; 48],
            rtmr2: [2u8; 48],
            rtmr3: [3u8; 48],
        };

        let hash = AttestationJoinHook::compute_measurement_hash(&rtmr_state);
        assert_eq!(hash.len(), 64); // SHA256 = 32 bytes = 64 hex chars
    }

    #[test]
    fn test_measurement_hash_deterministic() {
        let rtmr_state = RtmrState {
            rtmr0: [0u8; 48],
            rtmr1: [1u8; 48],
            rtmr2: [2u8; 48],
            rtmr3: [3u8; 48],
        };

        let hash1 = AttestationJoinHook::compute_measurement_hash(&rtmr_state);
        let hash2 = AttestationJoinHook::compute_measurement_hash(&rtmr_state);
        assert_eq!(hash1, hash2);
    }

    #[test]
    fn test_measurement_hash_different() {
        let rtmr_state1 = RtmrState {
            rtmr0: [0u8; 48],
            rtmr1: [1u8; 48],
            rtmr2: [2u8; 48],
            rtmr3: [3u8; 48],
        };

        let rtmr_state2 = RtmrState {
            rtmr0: [1u8; 48], // Different!
            rtmr1: [1u8; 48],
            rtmr2: [2u8; 48],
            rtmr3: [3u8; 48],
        };

        let hash1 = AttestationJoinHook::compute_measurement_hash(&rtmr_state1);
        let hash2 = AttestationJoinHook::compute_measurement_hash(&rtmr_state2);
        assert_ne!(hash1, hash2);
    }

    #[test]
    fn test_nonce_binding_valid() {
        let hook = AttestationJoinHook::new("http://localhost".to_string(), "test".to_string());
        
        let nonce = vec![1, 2, 3, 4, 5];
        let mut report_data = [0u8; 64];
        report_data[..5].copy_from_slice(&nonce);
        
        let attestation = TdxAttestation {
            quote: vec![],
            rtmr_state: RtmrState {
                rtmr0: [0u8; 48],
                rtmr1: [0u8; 48],
                rtmr2: [0u8; 48],
                rtmr3: [0u8; 48],
            },
            report_data,
            timestamp: 0,
        };
        
        let result = hook.verify_nonce_binding(&attestation, &nonce, &nonce);
        assert!(result.is_ok());
    }

    #[test]
    fn test_nonce_binding_mismatch_provided() {
        let hook = AttestationJoinHook::new("http://localhost".to_string(), "test".to_string());
        
        let expected_nonce = vec![1, 2, 3, 4, 5];
        let provided_nonce = vec![9, 9, 9, 9, 9]; // Different!
        let mut report_data = [0u8; 64];
        report_data[..5].copy_from_slice(&expected_nonce);
        
        let attestation = TdxAttestation {
            quote: vec![],
            rtmr_state: RtmrState {
                rtmr0: [0u8; 48],
                rtmr1: [0u8; 48],
                rtmr2: [0u8; 48],
                rtmr3: [0u8; 48],
            },
            report_data,
            timestamp: 0,
        };
        
        let result = hook.verify_nonce_binding(&attestation, &expected_nonce, &provided_nonce);
        assert!(result.is_err());
        assert!(matches!(result.unwrap_err(), ConsensusError::InvalidJoinRequest(_)));
    }

    #[test]
    fn test_nonce_binding_not_in_report_data() {
        let hook = AttestationJoinHook::new("http://localhost".to_string(), "test".to_string());
        
        let nonce = vec![1, 2, 3, 4, 5];
        let report_data = [0u8; 64]; // Nonce NOT in report_data
        
        let attestation = TdxAttestation {
            quote: vec![],
            rtmr_state: RtmrState {
                rtmr0: [0u8; 48],
                rtmr1: [0u8; 48],
                rtmr2: [0u8; 48],
                rtmr3: [0u8; 48],
            },
            report_data,
            timestamp: 0,
        };
        
        let result = hook.verify_nonce_binding(&attestation, &nonce, &nonce);
        assert!(result.is_err());
        assert!(matches!(result.unwrap_err(), ConsensusError::InvalidJoinRequest(_)));
    }

    #[test]
    fn test_measurement_registry_client_new() {
        let client = MeasurementRegistryClient::new("http://localhost:9000".to_string());
        assert_eq!(client.base_url, "http://localhost:9000");
    }

    #[test]
    fn test_attestation_hook_new() {
        let hook = AttestationJoinHook::new(
            "http://localhost:9000".to_string(),
            "test-namespace".to_string(),
        );
        assert_eq!(hook.registry.base_url, "http://localhost:9000");
        assert_eq!(hook.namespace, "test-namespace");
        // Policy is now created immediately in new()
    }

    #[test]
    fn test_measurement_hash_all_zeros() {
        let rtmr_state = RtmrState {
            rtmr0: [0u8; 48],
            rtmr1: [0u8; 48],
            rtmr2: [0u8; 48],
            rtmr3: [0u8; 48],
        };

        let hash = AttestationJoinHook::compute_measurement_hash(&rtmr_state);
        // All zeros should still produce a valid hash
        assert_eq!(hash.len(), 64);
        // Verify it's actually a hash (not all zeros)
        assert_ne!(hash, "0".repeat(64));
    }

    #[test]
    fn test_measurement_hash_all_ones() {
        let rtmr_state = RtmrState {
            rtmr0: [0xFFu8; 48],
            rtmr1: [0xFFu8; 48],
            rtmr2: [0xFFu8; 48],
            rtmr3: [0xFFu8; 48],
        };

        let hash = AttestationJoinHook::compute_measurement_hash(&rtmr_state);
        assert_eq!(hash.len(), 64);
    }

    #[test]
    fn test_nonce_binding_large_nonce() {
        let hook = AttestationJoinHook::new("http://localhost".to_string(), "test".to_string());
        
        // Nonce that fills full report_data
        let nonce = vec![42u8; 64];
        let report_data = [42u8; 64]; // Nonce fills entire report_data
        
        let attestation = TdxAttestation {
            quote: vec![],
            rtmr_state: RtmrState {
                rtmr0: [0u8; 48],
                rtmr1: [0u8; 48],
                rtmr2: [0u8; 48],
                rtmr3: [0u8; 48],
            },
            report_data,
            timestamp: 0,
        };
        
        let result = hook.verify_nonce_binding(&attestation, &nonce, &nonce);
        assert!(result.is_ok());
    }
}


