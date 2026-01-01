// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

//! TDX attestation verification.
//!
//! This module implements verification of TDX attestations against a policy.
//! Verification includes:
//! - Quote structure validation
//! - RTMR measurement checks against allowlists
//! - TCB version validation
//! - Attestation age verification
//! - Report data binding verification
//!
//! Note: Cryptographic signature verification of the quote (DCAP) is not
//! yet implemented. This requires integration with Intel's verification
//! libraries or a remote verification service.

use crate::error::{Error, Result};
use crate::quote::{parse_quote, Quote};
use crate::types::{RtmrState, TdxAttestation, VerificationPolicy, VerificationResult};
use chrono::Utc;
use std::time::{SystemTime, UNIX_EPOCH};

/// Verify a TDX attestation against a policy.
///
/// This performs a comprehensive verification of the attestation including:
///
/// 1. **Attestation age check**: Ensure the attestation is not too old
/// 2. **Quote parsing**: Parse and validate the binary quote structure
/// 3. **Quote header validation**: Check TEE type, key type, etc.
/// 4. **Report data binding**: Verify report data matches between quote and attestation
/// 5. **RTMR consistency**: Verify RTMR values match between quote and attestation
/// 6. **RTMR policy check**: Verify RTMR values against policy allowlists
/// 7. **TCB version check**: Verify platform TCB meets minimum requirements
///
/// # Arguments
///
/// * `attestation` - The attestation to verify
/// * `policy` - Verification policy defining trust boundaries
///
/// # Returns
///
/// A `VerificationResult` indicating success or failure with details.
///
/// # Security Note
///
/// This verification does NOT include cryptographic signature verification
/// of the quote. In a production deployment, you should either:
/// - Integrate Intel DCAP quote verification libraries
/// - Send the quote to a remote verification service (e.g., Intel Trust Authority)
/// - Use a hardware-backed quote verification solution
pub fn verify(
    attestation: &TdxAttestation,
    policy: &VerificationPolicy,
) -> Result<VerificationResult> {
    tracing::debug!("Starting TDX attestation verification");

    // Step 1: Check attestation age
    let current_time = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|e| Error::SystemTime(e.to_string()))?
        .as_secs();

    let age_seconds = current_time.saturating_sub(attestation.timestamp);
    if age_seconds > policy.max_age_seconds {
        return Ok(VerificationResult {
            verified: false,
            tcb_status: "Unknown".to_string(),
            advisory_ids: Vec::new(),
            verified_at: Utc::now(),
            error: Some(format!(
                "Attestation expired: age {}s exceeds maximum {}s",
                age_seconds, policy.max_age_seconds
            )),
        });
    }
    tracing::debug!(
        age_seconds,
        max_age = policy.max_age_seconds,
        "Attestation age check passed"
    );

    // Step 2: Parse quote
    let quote = parse_quote(&attestation.quote)?;
    tracing::debug!(version = quote.version(), "Quote parsed successfully");

    // Step 3: Quote header already validated during parsing
    tracing::debug!("Quote header validation passed");

    // Step 4: Verify report data binding
    verify_report_data_binding(&quote, &attestation.report_data)?;
    tracing::debug!("Report data binding verification passed");

    // Step 5: Verify RTMR consistency (quote vs attestation)
    verify_rtmr_consistency(&quote, &attestation.rtmr_state)?;
    tracing::debug!("RTMR consistency check passed");

    // Step 6: Verify RTMR values against policy
    verify_rtmr_policy(&attestation.rtmr_state, policy)?;
    tracing::debug!("RTMR policy verification passed");

    // Step 7: Verify TCB version
    verify_tcb_version(&quote, policy)?;
    tracing::debug!("TCB version verification passed");

    tracing::debug!("TDX attestation verification succeeded");

    Ok(VerificationResult {
        verified: true,
        tcb_status: "Unknown (signature not verified)".to_string(),
        advisory_ids: Vec::new(),
        verified_at: Utc::now(),
        error: None,
    })
}

/// Verify that report data in the quote matches the expected value.
///
/// The report data is a 64-byte field that can be used to bind the
/// attestation to a specific context (e.g., a nonce in a challenge-response).
fn verify_report_data_binding(quote: &Quote, expected: &[u8; 64]) -> Result<()> {
    let quote_report_data = quote.report_data();

    if quote_report_data.len() != 64 {
        return Err(Error::InvalidReportData(format!(
            "Quote report data has invalid length: {}",
            quote_report_data.len()
        )));
    }

    if quote_report_data != expected {
        return Err(Error::ReportDataMismatch {
            expected: hex::encode(expected),
            actual: hex::encode(quote_report_data),
        });
    }

    Ok(())
}

/// Verify that RTMR values in the quote match those in the attestation structure.
///
/// This ensures the attestation structure accurately represents what's
/// actually in the signed quote.
fn verify_rtmr_consistency(quote: &Quote, rtmr_state: &RtmrState) -> Result<()> {
    let quote_rtmr0 = to_array_48(quote.rtmr_0())?;
    let quote_rtmr1 = to_array_48(quote.rtmr_1())?;
    let quote_rtmr2 = to_array_48(quote.rtmr_2())?;
    let quote_rtmr3 = to_array_48(quote.rtmr_3())?;

    if rtmr_state.rtmr0 != quote_rtmr0 {
        return Err(Error::RtmrMismatch);
    }
    if rtmr_state.rtmr1 != quote_rtmr1 {
        return Err(Error::RtmrMismatch);
    }
    if rtmr_state.rtmr2 != quote_rtmr2 {
        return Err(Error::RtmrMismatch);
    }
    if rtmr_state.rtmr3 != quote_rtmr3 {
        return Err(Error::RtmrMismatch);
    }

    Ok(())
}

/// Verify RTMR values against policy allowlists.
///
/// Each RTMR is checked against its allowlist:
/// - If allowlist is empty: any value is accepted
/// - If allowlist is non-empty: value MUST be in the allowlist
fn verify_rtmr_policy(rtmr_state: &RtmrState, policy: &VerificationPolicy) -> Result<()> {
    let trusted = &policy.trusted_rtmrs;

    // Check each RTMR against its allowlist.
    // We iterate directly over (index, value) pairs to avoid Option handling.
    let rtmrs: [(u8, &[u8; 48]); 4] = [
        (0, &rtmr_state.rtmr0),
        (1, &rtmr_state.rtmr1),
        (2, &rtmr_state.rtmr2),
        (3, &rtmr_state.rtmr3),
    ];

    for (index, rtmr_value) in rtmrs {
        if !trusted.is_trusted(index, rtmr_value) {
            return Err(Error::UntrustedRtmr { register: index });
        }
    }

    Ok(())
}

/// Verify that the platform's TCB version meets minimum requirements.
///
/// The TCB (Trusted Computing Base) version indicates the security
/// patch level of the platform. Older versions may have known vulnerabilities.
///
/// Uses component-wise comparison: each of the 16 SVN bytes must be >=
/// the corresponding minimum. This follows Intel's TCB comparison semantics
/// where each component represents an independent security version number.
fn verify_tcb_version(quote: &Quote, policy: &VerificationPolicy) -> Result<()> {
    let tcb_svn = quote.tcb_svn();
    let min_svn = &policy.min_tcb_version.cpusvn;

    // Component-wise comparison: each SVN component must meet or exceed minimum
    for (current, minimum) in tcb_svn.iter().zip(min_svn.iter()) {
        if current < minimum {
            return Err(Error::TcbTooOld {
                current: hex::encode(tcb_svn),
                minimum: hex::encode(min_svn),
            });
        }
    }

    Ok(())
}

/// Convert a byte slice to a fixed-size 48-byte array.
///
/// Returns an error if the slice is not exactly 48 bytes.
fn to_array_48(slice: &[u8]) -> Result<[u8; 48]> {
    if slice.len() != 48 {
        return Err(Error::QuoteParsing(format!(
            "Expected 48 bytes, got {}",
            slice.len()
        )));
    }

    let mut array = [0u8; 48];
    array.copy_from_slice(slice);
    Ok(array)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::types::{TcbVersion, TrustedMeasurements};

    fn create_test_policy() -> VerificationPolicy {
        VerificationPolicy {
            trusted_rtmrs: TrustedMeasurements::new(),
            min_tcb_version: TcbVersion::default(),
            max_age_seconds: 300,
        }
    }

    #[test]
    fn test_report_data_binding() {
        let report_data = [0x42u8; 64];

        // Mock quote with matching report data
        let mut quote_bytes = vec![0u8; 48 + 584];
        quote_bytes[0] = 4; // version 4
        quote_bytes[4] = 0x81; // TEE type TDX
        quote_bytes[2] = 0x02; // ECDSA P-256

        // Set report data in quote body (starts at offset 48 + 520)
        let report_data_offset = 48 + 520;
        quote_bytes[report_data_offset..report_data_offset + 64].copy_from_slice(&report_data);

        let quote = parse_quote(&quote_bytes).unwrap();

        // Should succeed with matching data
        assert!(verify_report_data_binding(&quote, &report_data).is_ok());

        // Should fail with different data
        let different_data = [0x43u8; 64];
        assert!(verify_report_data_binding(&quote, &different_data).is_err());
    }

    #[test]
    fn test_rtmr_consistency() {
        let rtmr_state = RtmrState::new([1u8; 48], [2u8; 48], [3u8; 48], [4u8; 48]);

        // Create mock quote with matching RTMRs
        let mut quote_bytes = vec![0u8; 48 + 584];
        quote_bytes[0] = 4; // version 4
        quote_bytes[4] = 0x81; // TEE type TDX
        quote_bytes[2] = 0x02; // ECDSA P-256

        // Set RTMRs in quote body
        let rtmr_base = 48 + 328;
        quote_bytes[rtmr_base..rtmr_base + 48].copy_from_slice(&[1u8; 48]); // RTMR0
        quote_bytes[rtmr_base + 48..rtmr_base + 96].copy_from_slice(&[2u8; 48]); // RTMR1
        quote_bytes[rtmr_base + 96..rtmr_base + 144].copy_from_slice(&[3u8; 48]); // RTMR2
        quote_bytes[rtmr_base + 144..rtmr_base + 192].copy_from_slice(&[4u8; 48]); // RTMR3

        let quote = parse_quote(&quote_bytes).unwrap();

        // Should succeed with matching RTMRs
        assert!(verify_rtmr_consistency(&quote, &rtmr_state).is_ok());

        // Should fail with different RTMRs
        let different_state = RtmrState::new([5u8; 48], [6u8; 48], [7u8; 48], [8u8; 48]);
        assert!(verify_rtmr_consistency(&quote, &different_state).is_err());
    }

    #[test]
    fn test_rtmr_policy_empty_allowlist() {
        let rtmr_state = RtmrState::new([1u8; 48], [2u8; 48], [3u8; 48], [4u8; 48]);
        let policy = create_test_policy();

        // Empty allowlists should accept any value
        assert!(verify_rtmr_policy(&rtmr_state, &policy).is_ok());
    }

    #[test]
    fn test_rtmr_policy_with_allowlist() {
        let rtmr_state = RtmrState::new([1u8; 48], [2u8; 48], [3u8; 48], [4u8; 48]);

        let mut trusted = TrustedMeasurements::new();
        trusted.add(0, [1u8; 48]); // Allow RTMR0 value
        trusted.add(1, [2u8; 48]); // Allow RTMR1 value
        trusted.add(2, [3u8; 48]); // Allow RTMR2 value
        trusted.add(3, [4u8; 48]); // Allow RTMR3 value

        let policy = VerificationPolicy {
            trusted_rtmrs: trusted,
            min_tcb_version: TcbVersion::default(),
            max_age_seconds: 300,
        };

        // Should pass with matching values
        assert!(verify_rtmr_policy(&rtmr_state, &policy).is_ok());

        // Should fail with non-matching value
        let different_state = RtmrState::new([99u8; 48], [2u8; 48], [3u8; 48], [4u8; 48]);
        assert!(verify_rtmr_policy(&different_state, &policy).is_err());
    }

    #[test]
    fn test_tcb_version_check() {
        let mut quote_bytes = vec![0u8; 48 + 584];
        quote_bytes[0] = 4; // version 4
        quote_bytes[4] = 0x81; // TEE type TDX
        quote_bytes[2] = 0x02; // ECDSA P-256

        // Set TCB SVN in quote body (offset 48)
        quote_bytes[48..48 + 16].copy_from_slice(&[5u8; 16]);

        let quote = parse_quote(&quote_bytes).unwrap();

        // Policy requiring lower TCB should pass
        let mut policy = create_test_policy();
        policy.min_tcb_version.cpusvn = [4u8; 16];
        assert!(verify_tcb_version(&quote, &policy).is_ok());

        // Policy requiring higher TCB should fail
        policy.min_tcb_version.cpusvn = [6u8; 16];
        assert!(verify_tcb_version(&quote, &policy).is_err());
    }

    #[test]
    fn test_tcb_version_component_wise_comparison() {
        let mut quote_bytes = vec![0u8; 48 + 584];
        quote_bytes[0] = 4; // version 4
        quote_bytes[4] = 0x81; // TEE type TDX
        quote_bytes[2] = 0x02; // ECDSA P-256

        // Set TCB SVN: first component high (10), rest low (0)
        let mut tcb_svn = [0u8; 16];
        tcb_svn[0] = 10;
        quote_bytes[48..48 + 16].copy_from_slice(&tcb_svn);

        let quote = parse_quote(&quote_bytes).unwrap();
        let mut policy = create_test_policy();

        // Policy: first component low (1), second component high (9)
        // Should FAIL because quote's second component (0) < policy's second component (9)
        policy.min_tcb_version.cpusvn = [1, 9, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
        assert!(verify_tcb_version(&quote, &policy).is_err());

        // Policy: all components low (1)
        // Should PASS because quote's first component (10) >= 1, rest are equal (0 >= 0 fails, so adjust)
        policy.min_tcb_version.cpusvn = [1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
        assert!(verify_tcb_version(&quote, &policy).is_ok());

        // Policy: first component matches (10), rest zero
        // Should PASS because all components equal or exceed
        policy.min_tcb_version.cpusvn = [10, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
        assert!(verify_tcb_version(&quote, &policy).is_ok());

        // Policy: first component exceeds quote (11)
        // Should FAIL
        policy.min_tcb_version.cpusvn = [11, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
        assert!(verify_tcb_version(&quote, &policy).is_err());
    }

    #[test]
    fn test_to_array_48() {
        // Test exact size
        let exact = vec![0x42u8; 48];
        assert!(to_array_48(&exact).is_ok());

        // Test wrong sizes
        assert!(to_array_48(&vec![0u8; 47]).is_err());
        assert!(to_array_48(&vec![0u8; 49]).is_err());
        assert!(to_array_48(&vec![]).is_err());
    }
}
