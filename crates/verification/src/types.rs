// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

use serde::{Deserialize, Serialize};

/// Verification policy for TDX attestations
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VerificationPolicy {
    /// Trusted RTMR measurements
    pub trusted_rtmr_values: TrustedMeasurements,
    /// Minimum required TCB version
    pub min_tcb_version: TcbVersion,
    /// Maximum age of attestation in seconds
    pub max_quote_age_seconds: u64,
}

/// Trusted measurement values for verification
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TrustedMeasurements {
    /// Trusted boot measurements (RTMR0) - hex encoded
    #[serde(
        serialize_with = "serialize_rtmr_list",
        deserialize_with = "deserialize_rtmr_list"
    )]
    pub rtmr0_allowlist: Vec<[u8; 48]>,
    /// Trusted kernel measurements (RTMR1) - hex encoded
    #[serde(
        serialize_with = "serialize_rtmr_list",
        deserialize_with = "deserialize_rtmr_list"
    )]
    pub rtmr1_allowlist: Vec<[u8; 48]>,
    /// Trusted application measurements (RTMR2) - hex encoded
    #[serde(
        serialize_with = "serialize_rtmr_list",
        deserialize_with = "deserialize_rtmr_list"
    )]
    pub rtmr2_allowlist: Vec<[u8; 48]>,
    /// Trusted reserved measurements (RTMR3) - hex encoded
    #[serde(
        serialize_with = "serialize_rtmr_list",
        deserialize_with = "deserialize_rtmr_list"
    )]
    pub rtmr3_allowlist: Vec<[u8; 48]>,
}

/// TCB (Trusted Computing Base) version information
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TcbVersion {
    /// CPU security version number
    pub cpusvn: [u8; 16],
    /// Platform Configuration Enclave security version number
    pub pcesvn: u16,
    /// TEE TCB security version number
    pub tee_tcb_svn: [u8; 16],
}

/// Verification result containing claims and status
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VerificationResult {
    /// Whether verification succeeded
    pub verified: bool,
    /// TCB status from Intel DCAP
    pub tcb_status: String,
    /// Quote verification result
    pub quote_verification_result: String,
    /// Collateral expiration status
    pub collateral_expiration_status: String,
    /// Security advisory IDs
    pub advisory_ids: Vec<String>,
    /// Verified timestamp
    pub verified_at: chrono::DateTime<chrono::Utc>,
    /// Error message if verification failed
    pub error: Option<String>,
}

impl Default for VerificationPolicy {
    fn default() -> Self {
        Self {
            trusted_rtmr_values: TrustedMeasurements {
                rtmr0_allowlist: Vec::new(),
                rtmr1_allowlist: Vec::new(),
                rtmr2_allowlist: Vec::new(),
                rtmr3_allowlist: Vec::new(),
            },
            min_tcb_version: TcbVersion {
                cpusvn: [0; 16],
                pcesvn: 0,
                tee_tcb_svn: [0; 16],
            },
            max_quote_age_seconds: 300, // 5 minutes
        }
    }
}

impl TrustedMeasurements {
    /// Create new trusted measurements with empty allowlists
    #[must_use] 
    pub const fn new() -> Self {
        Self {
            rtmr0_allowlist: Vec::new(),
            rtmr1_allowlist: Vec::new(),
            rtmr2_allowlist: Vec::new(),
            rtmr3_allowlist: Vec::new(),
        }
    }

    /// Add a trusted RTMR0 value
    pub fn add_rtmr0(&mut self, value: [u8; 48]) {
        self.rtmr0_allowlist.push(value);
    }

    /// Add a trusted RTMR1 value
    pub fn add_rtmr1(&mut self, value: [u8; 48]) {
        self.rtmr1_allowlist.push(value);
    }

    /// Add a trusted RTMR2 value
    pub fn add_rtmr2(&mut self, value: [u8; 48]) {
        self.rtmr2_allowlist.push(value);
    }

    /// Add a trusted RTMR3 value
    pub fn add_rtmr3(&mut self, value: [u8; 48]) {
        self.rtmr3_allowlist.push(value);
    }

    /// Check if an RTMR value is in the allowlist
    #[must_use] 
    pub fn is_rtmr_trusted(&self, rtmr_index: usize, value: &[u8; 48]) -> bool {
        match rtmr_index {
            0 => self.rtmr0_allowlist.contains(value),
            1 => self.rtmr1_allowlist.contains(value),
            2 => self.rtmr2_allowlist.contains(value),
            3 => self.rtmr3_allowlist.contains(value),
            _ => false,
        }
    }
}

impl Default for TrustedMeasurements {
    fn default() -> Self {
        Self::new()
    }
}

// Helper functions for serializing/deserializing RTMR arrays
fn serialize_rtmr_list<S>(rtmrs: &Vec<[u8; 48]>, serializer: S) -> Result<S::Ok, S::Error>
where
    S: serde::Serializer,
{
    let hex_strings: Vec<String> = rtmrs.iter().map(hex::encode).collect();
    hex_strings.serialize(serializer)
}

fn deserialize_rtmr_list<'de, D>(deserializer: D) -> Result<Vec<[u8; 48]>, D::Error>
where
    D: serde::Deserializer<'de>,
{
    let hex_strings: Vec<String> = Vec::deserialize(deserializer)?;
    let mut rtmrs = Vec::new();
    
    for hex_str in hex_strings {
        let bytes = hex::decode(&hex_str).map_err(serde::de::Error::custom)?;
        if bytes.len() != 48 {
            return Err(serde::de::Error::custom(format!(
                "RTMR must be 48 bytes, got {}",
                bytes.len()
            )));
        }
        let mut rtmr = [0u8; 48];
        rtmr.copy_from_slice(&bytes);
        rtmrs.push(rtmr);
    }
    
    Ok(rtmrs)
}