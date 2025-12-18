// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

use thiserror::Error;

/// Errors that can occur during TDX attestation operations.
///
/// This enum covers all possible failure modes for both attestation
/// generation and verification operations.
#[derive(Debug, Error)]
pub enum Error {
    /// TDX platform is not available on this system.
    ///
    /// This typically means either:
    /// - Not running in a TDX guest VM
    /// - Required kernel modules are not loaded
    /// - TSM configfs is not mounted
    #[error("TDX platform not available")]
    PlatformUnavailable,

    /// Failed to access TSM configfs interface.
    ///
    /// The Trusted Security Module (TSM) configfs interface at
    /// /sys/kernel/config/tsm/report is the modern Linux kernel
    /// interface for attestation report generation.
    #[error("TSM configfs access failed: {0}")]
    TsmAccess(String),

    /// Quote generation failed.
    ///
    /// This error occurs when the kernel fails to generate a valid
    /// TDX quote through the TSM interface.
    #[error("Quote generation failed: {0}")]
    QuoteGeneration(String),

    /// Quote parsing failed.
    ///
    /// The binary quote structure could not be parsed. This may indicate
    /// a malformed quote or an unsupported quote version.
    #[error("Quote parsing failed: {0}")]
    QuoteParsing(String),

    /// Quote verification failed due to invalid signature.
    ///
    /// The cryptographic signature chain in the quote could not be
    /// verified against Intel's root of trust.
    #[error("Quote signature verification failed: {0}")]
    SignatureVerification(String),

    /// RTMR (Runtime Measurement Register) operation failed.
    #[error("RTMR operation failed: {0}")]
    RtmrOperation(String),

    /// Report data validation failed.
    ///
    /// Report data must be exactly 64 bytes and match between the
    /// quote and the attestation structure.
    #[error("Invalid report data: {0}")]
    InvalidReportData(String),

    /// TCB (Trusted Computing Base) version is too old.
    ///
    /// The platform's TCB level does not meet the minimum security
    /// version required by the verification policy.
    #[error("TCB version too old: current {current}, minimum {minimum}")]
    TcbTooOld {
        /// Current TCB version on the platform
        current: String,
        /// Minimum required TCB version
        minimum: String,
    },

    /// RTMR value is not in the policy allowlist.
    ///
    /// The measured value in the specified RTMR register does not
    /// match any of the trusted values in the verification policy.
    #[error("Untrusted RTMR value in register {register}")]
    UntrustedRtmr {
        /// RTMR register number (0-3)
        register: u8,
    },

    /// Attestation has expired.
    ///
    /// The attestation timestamp is older than the maximum age
    /// allowed by the verification policy.
    #[error("Attestation expired: age {age_seconds}s exceeds maximum {max_age_seconds}s")]
    AttestationExpired {
        /// Age of the attestation in seconds
        age_seconds: u64,
        /// Maximum allowed age in seconds
        max_age_seconds: u64,
    },

    /// Quote header validation failed.
    ///
    /// The quote header contains invalid or unexpected values,
    /// such as wrong TEE type or unsupported version.
    #[error("Invalid quote header: {0}")]
    InvalidQuoteHeader(String),

    /// Report data mismatch between quote and attestation.
    ///
    /// The report data embedded in the quote does not match the
    /// report data provided in the attestation structure.
    #[error("Report data mismatch: expected {expected}, got {actual}")]
    ReportDataMismatch {
        /// Expected report data value
        expected: String,
        /// Actual report data value found
        actual: String,
    },

    /// RTMR state inconsistency.
    ///
    /// The RTMR values in the attestation structure do not match
    /// the RTMR values embedded in the quote.
    #[error("RTMR state mismatch: quote and attestation RTMR values differ")]
    RtmrMismatch,

    /// I/O error occurred.
    #[error("I/O error: {0}")]
    Io(#[from] std::io::Error),

    /// System time error.
    #[error("System time error: {0}")]
    SystemTime(String),

    /// Serialization or deserialization error.
    #[error("Serialization error: {0}")]
    Serialization(String),
}

/// Result type alias for attestation operations.
pub type Result<T> = std::result::Result<T, Error>;
