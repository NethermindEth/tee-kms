// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

use thiserror::Error;

/// Errors that can occur during TDX verification
#[derive(Debug, Error)]
pub enum VerificationError {
    #[error("Quote signature verification failed")]
    InvalidQuoteSignature,
    
    #[error("TCB version too old: current {current}, minimum {minimum}")]
    TcbVersionTooOld { current: String, minimum: String },
    
    #[error("RTMR value not in allowlist: register {register}")]
    UntrustedRtmr { register: u8 },
    
    #[error("Attestation too old: {age_seconds}s > {max_age}s")]
    AttestationExpired { age_seconds: u64, max_age: u64 },
    
    #[error("Malformed quote structure")]
    MalformedQuote,
    
    #[error("DCAP verification failed: {0}")]
    DcapVerificationFailed(String),
    
    #[error("Quote parsing failed: {0}")]
    QuoteParsingFailed(String),
    
    #[error("Report data mismatch: expected {expected}, actual {actual}")]
    ReportDataMismatch { expected: String, actual: String },
    
    #[error("Invalid TEE type: {0}")]
    InvalidTeeType(String),
    
    #[error("Invalid MRCONFIGID")]
    InvalidMrConfigId,
    
    #[error("Base64 decode error: {0}")]
    Base64DecodeError(String),
    
    #[error("JSON serialization error: {0}")]
    JsonError(String),
    
    #[error("System time error: {0}")]
    SystemTimeError(String),
    
    #[error("Network error: {0}")]
    NetworkError(String),
}