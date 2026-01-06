//! TEE attestation verification backends.
//!
//! This module provides platform-specific attestation parsing and verification:
//! - [`TdxQuote`] / [`VerifiedTdxQuote`] - Intel TDX (DCAP verification)
//! - [`SnpReport`] / [`VerifiedSnpReport`] - AMD SEV-SNP (VCEK/VLEK verification)
//!
//! # Architecture
//!
//! ```text
//! Evidence (base64) ──► TdxQuote::from_base64() ──► TdxQuote (parsed)
//!                                                        │
//!                                                        ▼ verify_signature()
//!                                                   VerifiedTdxQuote
//!                                                        │
//!                                      ┌─────────────────┼─────────────────┐
//!                                      ▼                 ▼                 ▼
//!                              verify_report_data()  verify_tcb()  verify_measurements()
//! ```
//!
//! # Usage Examples
//!
//! ## Lightweight parsing (no signature verification)
//!
//! ```ignore
//! // Parse to extract instance_id without crypto overhead
//! let quote = TdxQuote::from_base64(evidence)?;
//! let instance_id = quote.instance_id();
//! ```
//!
//! ## Gossip verification (signature + binding only)
//!
//! ```ignore
//! let quote = TdxQuote::from_base64(evidence)?;
//! let verified = quote.verify_signature().await?;
//! verified.verify_report_data(&expected_binding)?;
//! ```
//!
//! ## Full attestation verification
//!
//! ```ignore
//! let quote = TdxQuote::from_base64(evidence)?;
//! let verified = quote.verify_signature().await?;
//! verified.verify_report_data(&challenge)?;
//! verified.verify_debug(trusted.debug_allowed)?;
//! if let Some(min_tcb) = &trusted.minimum_tcb {
//!     verified.verify_tcb(min_tcb)?;
//! }
//! verified.verify_measurements(trusted)?;
//! ```

mod sev_snp;
mod tdx;

pub use sev_snp::{SnpReport, VerifiedSnpReport};
pub use tdx::{TdxQuote, VerifiedTdxQuote};

use kbs_types::Tee;
use std::path::Path;

// ============================================================================
// Platform Detection
// ============================================================================

/// Check if a TEE platform is available on this system.
///
/// # Platform-specific checks
/// - **TDX**: Checks for `/sys/kernel/config/tsm/report` or `/dev/tdx_guest`
/// - **SEV-SNP**: Checks for `/dev/sev-guest`
#[must_use]
pub fn is_tee_available(tee: Tee) -> bool {
    match tee {
        Tee::Tdx => {
            Path::new("/sys/kernel/config/tsm/report").exists()
                || Path::new("/dev/tdx_guest").exists()
        }
        Tee::Snp => Path::new("/dev/sev-guest").exists(),
        _ => false,
    }
}

/// Detect which TEE platform is available on this system.
///
/// Returns the first available TEE platform, preferring TDX over SEV-SNP.
/// Returns `None` if no TEE platform is detected.
#[must_use]
pub fn detect_available_tee() -> Option<Tee> {
    if is_tee_available(Tee::Tdx) {
        Some(Tee::Tdx)
    } else if is_tee_available(Tee::Snp) {
        Some(Tee::Snp)
    } else {
        None
    }
}

/// Detect TEE type from evidence JSON structure.
///
/// - TDX evidence contains a `"quote"` field
/// - SEV-SNP evidence contains an `"attestation_report"` field
#[must_use]
pub fn detect_tee_type(evidence: &serde_json::Value) -> Option<Tee> {
    if evidence.get("quote").is_some() {
        Some(Tee::Tdx)
    } else if evidence.get("attestation_report").is_some() {
        Some(Tee::Snp)
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_detect_tee_type_tdx() {
        let evidence = serde_json::json!({ "quote": "base64data" });
        assert_eq!(detect_tee_type(&evidence), Some(Tee::Tdx));
    }

    #[test]
    fn test_detect_tee_type_snp() {
        let evidence = serde_json::json!({ "attestation_report": {} });
        assert_eq!(detect_tee_type(&evidence), Some(Tee::Snp));
    }

    #[test]
    fn test_detect_tee_type_unknown() {
        let evidence = serde_json::json!({ "unknown": "data" });
        assert_eq!(detect_tee_type(&evidence), None);
    }
}
