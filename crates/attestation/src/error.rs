// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

use thiserror::Error;

/// Errors that can occur during TDX attestation
#[derive(Debug, Error)]
pub enum AttestationError {
    #[error("TDX device not available")]
    TdxNotAvailable,
    
    #[error("Failed to read quote: {0}")]
    QuoteGenerationFailed(String),
    
    #[error("RTMR extend failed: {0}")]
    RtmrExtendFailed(String),
    
    #[error("Invalid report data: {0}")]
    InvalidReportData(String),
    
    #[error("Failed to open TDX guest device: {0}")]
    DeviceOpenFailed(String),
    
    #[error("IOCTL operation failed: {0}")]
    IoctlFailed(String),
    
    #[error("Failed to parse TD report: {0}")]
    ReportParseFailed(String),
    
    #[error("Invalid RTMR index: {0}")]
    InvalidRtmrIndex(u64),
    
    #[error("System time error: {0}")]
    SystemTimeError(String),
}