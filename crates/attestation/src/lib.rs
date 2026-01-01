// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

//! TDX Attestation Library
//!
//! This library provides a complete solution for Intel TDX attestation,
//! including quote generation, RTMR management, and verification.
//!
//! # Architecture
//!
//! The library is built around three main operations:
//!
//! 1. **Quote Generation**: Generate cryptographically-signed attestations
//!    using the Linux kernel's TSM (Trusted Security Module) configfs interface.
//!
//! 2. **RTMR Management**: Read and extend Runtime Measurement Registers,
//!    which track the integrity of firmware, kernel, and application code.
//!
//! 3. **Verification**: Validate attestations against a policy defining
//!    trusted measurements and minimum security levels.
//!
//! # Quick Start
//!
//! ## Generating an Attestation
//!
//! ```no_run
//! use attestation::TdxAttestation;
//!
//! # fn main() -> Result<(), attestation::Error> {
//! // Generate attestation with custom report data (e.g., a nonce)
//! let report_data = [0x42u8; 64];
//! let attestation = TdxAttestation::generate(&report_data)?;
//!
//! // Serialize for transmission
//! let json = serde_json::to_string(&attestation)?;
//! # Ok(())
//! # }
//! ```
//!
//! ## Verifying an Attestation
//!
//! ```no_run
//! use attestation::{TdxAttestation, VerificationPolicy};
//!
//! # fn main() -> Result<(), attestation::Error> {
//! // Create a policy
//! let mut policy = VerificationPolicy::default();
//! policy.max_age_seconds = 300; // 5 minutes
//!
//! // Add trusted RTMR values (optional)
//! policy.trusted_rtmrs.add(2, [0x42u8; 48]); // Trust specific app measurement
//!
//! // Verify the attestation
//! # let attestation = TdxAttestation { quote: vec![], rtmr_state: attestation::RtmrState::new([0;48],[0;48],[0;48],[0;48]), report_data: [0;64], timestamp: 0 };
//! let result = attestation.verify(&policy)?;
//!
//! if result.verified {
//!     println!("Attestation verified successfully");
//! } else {
//!     println!("Verification failed: {:?}", result.error);
//! }
//! # Ok(())
//! # }
//! ```
//!
//! ## Working with RTMRs
//!
//! ```no_run
//! use attestation::Platform;
//!
//! # fn main() -> Result<(), attestation::Error> {
//! // Check if TDX is available
//! if !Platform::is_available() {
//!     eprintln!("TDX not available");
//!     return Ok(());
//! }
//!
//! // Read current RTMR state
//! let rtmr_state = Platform::read_rtmr_state()?;
//! println!("RTMR0: {}", hex::encode(rtmr_state.rtmr0));
//!
//! // Extend RTMR2 with application hash
//! let app_hash = b"my-application-v1.0.0";
//! Platform::extend_rtmr(2, app_hash)?;
//! # Ok(())
//! # }
//! ```
//!
//! # Security Considerations
//!
//! ## Quote Signature Verification
//!
//! This library does NOT currently perform cryptographic signature verification
//! of TDX quotes. The verification function validates:
//! - Quote structure and format
//! - RTMR measurements against policy
//! - TCB version requirements
//! - Attestation age
//!
//! For production use, you should integrate one of:
//! - Intel DCAP verification libraries
//! - Intel Trust Authority (cloud verification service)
//! - A custom verification service with access to Intel collateral
//!
//! ## RTMR Best Practices
//!
//! - RTMR0 and RTMR1 are typically managed by firmware and kernel
//! - Use RTMR2 for application measurements
//! - Extend RTMRs in a deterministic order
//! - Document what each RTMR extension represents
//! - Never extend RTMRs with sensitive data (they are public)
//!
//! ## Replay Protection
//!
//! Attestations include a timestamp and report_data field:
//! - Use report_data for challenge-response protocols (embed a nonce)
//! - Set appropriate max_age_seconds in verification policy
//! - Verify the report_data matches your expected value
//!
//! # Platform Requirements
//!
//! - Intel TDX-capable CPU (4th Gen Xeon Scalable or newer)
//! - Linux kernel 6.7+ with TSM configfs support
//! - Guest kernel compiled with CONFIG_TSM=y and CONFIG_INTEL_TDX_GUEST=y
//! - Running inside a TDX guest VM
//!
//! # References
//!
//! - [Intel TDX Architecture Specification](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-trust-domain-extensions.html)
//! - [Linux TSM configfs ABI](https://docs.kernel.org/ABI/testing/configfs-tsm-report)
//! - [td-shim Specification](https://github.com/confidential-containers/td-shim/blob/main/doc/tdshim_spec.md)

/// Certificate chain parsing for quotes
pub mod certs;

/// Error types for attestation operations
pub mod error;

/// TDX quote parsing and structures
pub mod quote;

/// RTMR management functions
pub mod rtmr;

/// TSM configfs interface
pub mod tsm;

/// Core types for attestations and policies
pub mod types;

/// Attestation verification logic
pub mod verification;

// Re-export main types
pub use error::{Error, Result};
pub use types::{
    RtmrState, TcbVersion, TdxAttestation, TrustedMeasurements, VerificationPolicy,
    VerificationResult,
};

use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

impl TdxAttestation {
    /// Generate a new TDX attestation with custom report data.
    ///
    /// This is the primary method for creating attestations. The report_data
    /// field allows binding the attestation to a specific context, such as
    /// a nonce in a challenge-response protocol.
    ///
    /// # Arguments
    ///
    /// * `report_data` - 64 bytes of custom data to embed in the quote.
    ///                   Typically a nonce, challenge, or hash of a session key.
    ///
    /// # Returns
    ///
    /// A complete attestation including quote, RTMR state, and timestamp.
    ///
    /// # Errors
    ///
    /// Returns an error if:
    /// - TDX platform is not available
    /// - TSM configfs access fails
    /// - Quote generation fails
    /// - RTMR state cannot be read
    ///
    /// # Example
    ///
    /// ```no_run
    /// use attestation::TdxAttestation;
    ///
    /// # fn main() -> Result<(), attestation::Error> {
    /// // Generate attestation with a random nonce
    /// let nonce = rand::random::<[u8; 32]>();
    /// let mut report_data = [0u8; 64];
    /// report_data[..32].copy_from_slice(&nonce);
    ///
    /// let attestation = TdxAttestation::generate(&report_data)?;
    /// # Ok(())
    /// # }
    /// ```
    pub fn generate(report_data: &[u8; 64]) -> Result<Self> {
        // Read current RTMR state
        let rtmr_state = rtmr::read_rtmr_state()?;

        // Generate quote using TSM configfs
        let tsm = tsm::TsmReportPath::new(tsm::TsmProvider::Tdx)?;
        let quote = tsm.generate_report(tsm::TsmReportData::Tdx(report_data.to_vec()))?;

        // Get current timestamp
        let timestamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|e| Error::SystemTime(e.to_string()))?
            .as_secs();

        Ok(Self {
            quote,
            rtmr_state,
            report_data: *report_data,
            timestamp,
        })
    }

    /// Generate an attestation with zero report data.
    ///
    /// This is a convenience method for cases where report data binding
    /// is not needed. For production use cases, prefer `generate()` with
    /// a proper nonce or challenge.
    pub fn generate_simple() -> Result<Self> {
        Self::generate(&[0u8; 64])
    }

    /// Verify this attestation against a verification policy.
    ///
    /// This performs comprehensive verification including quote parsing,
    /// RTMR checks, TCB version validation, and attestation age verification.
    ///
    /// # Security Note
    ///
    /// This does NOT verify the cryptographic signature of the quote.
    /// See module-level documentation for details on integrating signature
    /// verification.
    ///
    /// # Arguments
    ///
    /// * `policy` - Verification policy defining trust boundaries
    ///
    /// # Example
    ///
    /// ```no_run
    /// use attestation::{TdxAttestation, VerificationPolicy};
    ///
    /// # fn main() -> Result<(), attestation::Error> {
    /// # let attestation = TdxAttestation { quote: vec![], rtmr_state: attestation::RtmrState::new([0;48],[0;48],[0;48],[0;48]), report_data: [0;64], timestamp: 0 };
    /// let policy = VerificationPolicy::default();
    /// let result = attestation.verify(&policy)?;
    ///
    /// if !result.verified {
    ///     eprintln!("Verification failed: {:?}", result.error);
    /// }
    /// # Ok(())
    /// # }
    /// ```
    pub fn verify(&self, policy: &VerificationPolicy) -> Result<VerificationResult> {
        verification::verify(self, policy)
    }
}

/// Platform-level TDX operations.
///
/// This struct provides static methods for platform detection and
/// RTMR management operations.
pub struct Platform;

impl Platform {
    /// Check if the TDX platform is available.
    ///
    /// This checks for:
    /// - TSM configfs at `/sys/kernel/config/tsm/report`
    /// - TDX guest device at `/dev/tdx_guest`
    ///
    /// Returns true if TDX attestation is available on this system.
    ///
    /// # Example
    ///
    /// ```no_run
    /// use attestation::Platform;
    ///
    /// if Platform::is_available() {
    ///     println!("Running in TDX guest");
    /// } else {
    ///     println!("Not a TDX guest");
    /// }
    /// ```
    pub fn is_available() -> bool {
        let tsm_available = Path::new("/sys/kernel/config/tsm/report").exists();
        let tdx_device_available = Path::new("/dev/tdx_guest").exists();

        // Both are required: TSM for quote generation, TDX device for RTMR reading
        tsm_available && tdx_device_available
    }

    /// Read the current state of all RTMR registers.
    ///
    /// This issues a TD report request to get the current values of all
    /// four RTMRs.
    ///
    /// # Errors
    ///
    /// Returns an error if:
    /// - TDX device is not available
    /// - ioctl call fails
    /// - Report parsing fails
    pub fn read_rtmr_state() -> Result<RtmrState> {
        rtmr::read_rtmr_state()
    }

    /// Read a single RTMR register value.
    ///
    /// # Arguments
    ///
    /// * `index` - RTMR index (0-3)
    ///
    /// # Errors
    ///
    /// Returns an error if the index is invalid or reading fails.
    pub fn read_rtmr(index: u8) -> Result<[u8; 48]> {
        rtmr::read_rtmr(index)
    }

    /// Extend an RTMR register with new data.
    ///
    /// This performs a SHA-384 extend operation on the specified RTMR.
    /// The data is padded to 48 bytes if necessary.
    ///
    /// # Arguments
    ///
    /// * `index` - RTMR index (0-3). Typically use RTMR2 for applications.
    /// * `data` - Data to extend into the RTMR (up to 48 bytes)
    ///
    /// # Example
    ///
    /// ```no_run
    /// use attestation::Platform;
    ///
    /// # fn main() -> Result<(), attestation::Error> {
    /// // Extend RTMR2 with application version
    /// let app_version = b"myapp-v1.2.3";
    /// Platform::extend_rtmr(2, app_version)?;
    /// # Ok(())
    /// # }
    /// ```
    pub fn extend_rtmr(index: u8, data: &[u8]) -> Result<()> {
        rtmr::extend_rtmr(index, data)
    }

    /// Convert a TPM PCR index to the corresponding RTMR index.
    ///
    /// This follows the td-shim specification mapping:
    /// - PCR 1, 7 → RTMR 0
    /// - PCR 2-6 → RTMR 1
    /// - PCR 8-15 → RTMR 2
    /// - Others → RTMR 3
    ///
    /// # Example
    ///
    /// ```
    /// use attestation::Platform;
    ///
    /// assert_eq!(Platform::pcr_to_rtmr(1), 0);
    /// assert_eq!(Platform::pcr_to_rtmr(8), 2);
    /// ```
    pub const fn pcr_to_rtmr(pcr: u64) -> u8 {
        rtmr::pcr_to_rtmr(pcr)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_platform_detection() {
        // This will vary depending on whether we're actually in a TDX guest
        let _available = Platform::is_available();
        // We can't assert a specific value without knowing the environment
    }

    #[test]
    fn test_pcr_to_rtmr() {
        assert_eq!(Platform::pcr_to_rtmr(1), 0);
        assert_eq!(Platform::pcr_to_rtmr(7), 0);
        assert_eq!(Platform::pcr_to_rtmr(2), 1);
        assert_eq!(Platform::pcr_to_rtmr(8), 2);
        assert_eq!(Platform::pcr_to_rtmr(16), 3);
    }
}
