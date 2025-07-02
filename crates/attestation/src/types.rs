// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

use serde::{Deserialize, Serialize};
use serde_big_array::BigArray;

/// TDX Attestation containing quote and RTMR state
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TdxAttestation {
    /// Raw TD quote from TDX 1.5
    pub quote: Vec<u8>,
    /// All 4 RTMR register values
    pub rtmr_state: RtmrState,
    /// Custom nonce/challenge data
    #[serde(with = "BigArray")]
    pub report_data: [u8; 64],
    /// Unix timestamp of attestation
    pub timestamp: u64,
}

/// RTMR (Runtime Measurement Register) state
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RtmrState {
    /// Initial measurement (BIOS/bootloader)
    #[serde(with = "BigArray")]
    pub rtmr0: [u8; 48],
    /// Kernel measurement
    #[serde(with = "BigArray")]
    pub rtmr1: [u8; 48],
    /// Application measurement (our binary)
    #[serde(with = "BigArray")]
    pub rtmr2: [u8; 48],
    /// Unused/reserved
    #[serde(with = "BigArray")]
    pub rtmr3: [u8; 48],
}

impl RtmrState {
    /// Create a new RTMR state from individual register values
    pub fn new(rtmr0: [u8; 48], rtmr1: [u8; 48], rtmr2: [u8; 48], rtmr3: [u8; 48]) -> Self {
        Self {
            rtmr0,
            rtmr1,
            rtmr2,
            rtmr3,
        }
    }

    /// Get RTMR value by index (0-3)
    pub fn get_rtmr(&self, index: usize) -> Option<&[u8; 48]> {
        match index {
            0 => Some(&self.rtmr0),
            1 => Some(&self.rtmr1),
            2 => Some(&self.rtmr2),
            3 => Some(&self.rtmr3),
            _ => None,
        }
    }
}