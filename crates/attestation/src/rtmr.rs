// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

//! Runtime Measurement Register (RTMR) management.
//!
//! This module provides functionality for reading and extending TDX RTMRs.
//! RTMRs are similar to TPM PCRs but specific to Intel TDX.
//!
//! ## RTMR Layout
//!
//! TDX provides 4 RTMRs (48 bytes each):
//! - RTMR0: Firmware measurements (BIOS, bootloader, td-shim)
//! - RTMR1: Kernel measurements (kernel image, initramfs)
//! - RTMR2: Application measurements (user applications, configurations)
//! - RTMR3: Reserved for future use
//!
//! ## PCR to RTMR Mapping
//!
//! Following the td-shim specification, TPM PCRs map to RTMRs as:
//! - PCR 1, 7 → RTMR0
//! - PCR 2-6 → RTMR1
//! - PCR 8-15 → RTMR2
//! - Others → RTMR3
//!
//! Reference: <https://github.com/confidential-containers/td-shim/blob/main/doc/tdshim_spec.md>

use crate::error::{Error, Result};
use crate::types::RtmrState;
use iocuddle::{Group, Ioctl, WriteRead};
use scroll::Pread;
use std::path::Path;

/// Path to TDX guest measurement interface (modern sysfs)
const TDX_MEASUREMENTS_PATH: &str = "/sys/devices/virtual/misc/tdx_guest/measurements";

/// Path to TDX guest ioctl device (for reading reports)
const TDX_GUEST_DEVICE: &str = "/dev/tdx_guest";

/// Size of RTMR register in bytes
#[allow(dead_code)]
const RTMR_SIZE: usize = 48;

/// Size of report data field in TDX report
#[allow(dead_code)]
const REPORT_DATA_SIZE: usize = 64;

/// TDX ioctl group identifier
const TDX: Group = Group::new(b'T');

/// TDX ioctl command to get TD report (0x1)
const TDX_CMD_GET_REPORT0: Ioctl<WriteRead, &TdxReportReq> = unsafe { TDX.write_read(0x1) };

/// Request structure for TDX_CMD_GET_REPORT0 ioctl.
///
/// This structure is passed to the TDX ioctl to request a TD report,
/// which contains the current RTMR values along with other platform
/// measurements.
#[repr(C)]
struct TdxReportReq {
    /// Input: Custom report data (typically zeros for RTMR reading)
    report_data: [u8; 64],

    /// Output: TD report (1024 bytes)
    td_report: [u8; 1024],
}

impl Default for TdxReportReq {
    fn default() -> Self {
        Self {
            report_data: [0; 64],
            td_report: [0; 1024],
        }
    }
}

/// Type header of TD report structure.
#[repr(C)]
#[derive(Pread)]
struct TdTransportType {
    /// Type of the TDREPORT (0 = SGX, 0x81 = TDX)
    type_: u8,

    /// Subtype of the TDREPORT (default 0)
    sub_type: u8,

    /// TDREPORT version (default 0)
    version: u8,

    /// Reserved for future use
    reserved: u8,
}

/// MAC-protected header of TD report (256 bytes).
#[repr(C)]
#[derive(Pread)]
struct ReportMac {
    /// TDREPORT type header
    type_: TdTransportType,

    /// Reserved
    reserved1: [u8; 12],

    /// CPU security version
    cpu_svn: [u8; 16],

    /// SHA384 hash of TEE TCB INFO
    tee_tcb_info_hash: [u8; 48],

    /// SHA384 hash of TDINFO_STRUCT
    tee_td_info_hash: [u8; 48],

    /// User-defined report data
    reportdata: [u8; 64],

    /// Reserved
    reserved2: [u8; 32],

    /// CPU MAC
    mac: [u8; 32],
}

/// TD measurement and configuration info (512 bytes).
#[repr(C)]
#[derive(Pread)]
struct TdInfo {
    /// TD attributes
    attr: [u8; 8],

    /// Extended features allowed mask
    xfam: u64,

    /// Build-time measurement (MRTD)
    mrtd: [u64; 6],

    /// Software-defined configuration ID
    mrconfigid: [u8; 48],

    /// Software-defined owner ID
    mrowner: [u64; 6],

    /// Software-defined owner configuration
    mrownerconfig: [u64; 6],

    /// Runtime measurement registers (4 × 48 bytes = 24 × u64)
    rtmr: [u64; 24],

    /// Reserved
    reserved: [u64; 14],
}

/// Complete TD report structure (1024 bytes).
///
/// This is the output of the TDCALL[TDG.MR.REPORT] instruction,
/// which provides the current state of all TD measurements.
#[repr(C)]
#[derive(Pread)]
struct TdReport {
    /// MAC-protected header (256 bytes)
    report_mac: ReportMac,

    /// Additional TCB elements (239 bytes)
    tee_tcb_info: [u8; 239],

    /// Reserved (17 bytes)
    reserved: [u8; 17],

    /// TD measurements and configuration (512 bytes)
    tdinfo: TdInfo,
}

impl TdReport {
    /// Extract RTMR value by index (0-3).
    ///
    /// Each RTMR is stored as 6 consecutive u64 values in little-endian,
    /// forming a 48-byte measurement.
    fn get_rtmr(&self, index: usize) -> Vec<u8> {
        assert!(index < 4, "RTMR index must be 0-3");

        let start = index * 6;
        let end = start + 6;
        let rtmr_u64s = &self.tdinfo.rtmr[start..end];

        let mut rtmr_bytes = Vec::with_capacity(48);
        for value in rtmr_u64s {
            rtmr_bytes.extend_from_slice(&value.to_le_bytes());
        }

        rtmr_bytes
    }

    /// Extract all four RTMR values.
    fn get_all_rtmrs(&self) -> [Vec<u8>; 4] {
        [
            self.get_rtmr(0),
            self.get_rtmr(1),
            self.get_rtmr(2),
            self.get_rtmr(3),
        ]
    }
}

/// Read current RTMR state by issuing a TD report request.
///
/// This uses the `/dev/tdx_guest` ioctl to get a complete TD report,
/// which includes all four RTMR values along with other measurements.
///
/// # Errors
///
/// Returns an error if:
/// - TDX device is not available
/// - ioctl call fails
/// - Report parsing fails
pub fn read_rtmr_state() -> Result<RtmrState> {
    let mut req = TdxReportReq::default();

    let mut fd = std::fs::File::open(TDX_GUEST_DEVICE).map_err(|e| {
        Error::RtmrOperation(format!("Failed to open {}: {}", TDX_GUEST_DEVICE, e))
    })?;

    TDX_CMD_GET_REPORT0.ioctl(&mut fd, &mut req).map_err(|e| {
        Error::RtmrOperation(format!("TDX_CMD_GET_REPORT0 ioctl failed: {e}"))
    })?;

    let td_report = req
        .td_report
        .pread::<TdReport>(0)
        .map_err(|e| Error::RtmrOperation(format!("Failed to parse TD report: {e}")))?;

    let rtmrs = td_report.get_all_rtmrs();

    // Convert Vec<u8> to [u8; 48]
    let mut rtmr0 = [0u8; 48];
    let mut rtmr1 = [0u8; 48];
    let mut rtmr2 = [0u8; 48];
    let mut rtmr3 = [0u8; 48];

    rtmr0.copy_from_slice(&rtmrs[0]);
    rtmr1.copy_from_slice(&rtmrs[1]);
    rtmr2.copy_from_slice(&rtmrs[2]);
    rtmr3.copy_from_slice(&rtmrs[3]);

    Ok(RtmrState::new(rtmr0, rtmr1, rtmr2, rtmr3))
}

/// Read a single RTMR value.
///
/// This is a convenience wrapper around `read_rtmr_state()` that
/// returns just one RTMR value.
///
/// # Arguments
///
/// * `index` - RTMR index (0-3)
///
/// # Errors
///
/// Returns an error if the index is invalid or reading fails.
pub fn read_rtmr(index: u8) -> Result<[u8; 48]> {
    if index > 3 {
        return Err(Error::RtmrOperation(format!(
            "Invalid RTMR index {}, must be 0-3",
            index
        )));
    }

    let state = read_rtmr_state()?;
    Ok(*state.get(index).unwrap())
}

/// Extend an RTMR register with new data.
///
/// This performs a SHA-384 extend operation:
/// ```text
/// RTMR_new = SHA384(RTMR_old || data_padded)
/// ```
///
/// The data is padded to 48 bytes if necessary. The extension is
/// performed by writing to the sysfs measurement interface.
///
/// # Arguments
///
/// * `index` - RTMR index (0-3)
/// * `data` - Data to extend into the RTMR (up to 48 bytes)
///
/// # Errors
///
/// Returns an error if:
/// - Index is invalid (not 0-3)
/// - Measurement interface is not available
/// - Write operation fails (permission denied, etc.)
pub fn extend_rtmr(index: u8, data: &[u8]) -> Result<()> {
    if index > 3 {
        return Err(Error::RtmrOperation(format!(
            "Invalid RTMR index {}, must be 0-3",
            index
        )));
    }

    if !Path::new(TDX_MEASUREMENTS_PATH).exists() {
        return Err(Error::RtmrOperation(format!(
            "TDX measurement interface not available at {}",
            TDX_MEASUREMENTS_PATH
        )));
    }

    // Pad data to 48 bytes
    let padded = pad_to_48(data);

    // Write to sysfs interface: rtmr<N>:sha384
    let path = format!("{}/rtmr{}:sha384", TDX_MEASUREMENTS_PATH, index);
    std::fs::write(&path, padded).map_err(|e| {
        Error::RtmrOperation(format!("Failed to extend RTMR{}: {}", index, e))
    })?;

    log::debug!("Extended RTMR{} with {} bytes", index, data.len());
    Ok(())
}

/// Convert TPM PCR index to TDX RTMR index.
///
/// This mapping follows the td-shim specification and UEFI CC spec:
/// - PCR 1, 7 → RTMR 0
/// - PCR 2-6 → RTMR 1
/// - PCR 8-15 → RTMR 2
/// - Others → RTMR 3
///
/// References:
/// - <https://github.com/confidential-containers/td-shim/blob/main/doc/tdshim_spec.md>
/// - <https://uefi.org/specs/UEFI/2.11/38_Confidential_Computing.html>
pub const fn pcr_to_rtmr(pcr: u64) -> u8 {
    match pcr {
        1 | 7 => 0,
        2..=6 => 1,
        8..=15 => 2,
        _ => 3,
    }
}

/// Pad data to 48 bytes for RTMR extension.
///
/// If data is longer than 48 bytes, it is truncated.
/// If data is shorter, it is zero-padded.
fn pad_to_48(data: &[u8]) -> [u8; 48] {
    let mut padded = [0u8; 48];
    let copy_len = std::cmp::min(data.len(), 48);
    padded[..copy_len].copy_from_slice(&data[..copy_len]);
    padded
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_pcr_to_rtmr_mapping() {
        // Test RTMR 0 mappings
        assert_eq!(pcr_to_rtmr(1), 0);
        assert_eq!(pcr_to_rtmr(7), 0);

        // Test RTMR 1 mappings
        for pcr in 2..=6 {
            assert_eq!(pcr_to_rtmr(pcr), 1);
        }

        // Test RTMR 2 mappings
        for pcr in 8..=15 {
            assert_eq!(pcr_to_rtmr(pcr), 2);
        }

        // Test RTMR 3 mappings (everything else)
        assert_eq!(pcr_to_rtmr(0), 3);
        assert_eq!(pcr_to_rtmr(16), 3);
        assert_eq!(pcr_to_rtmr(100), 3);
    }

    #[test]
    fn test_pad_to_48() {
        // Test exact size
        let exact = [0x42u8; 48];
        assert_eq!(pad_to_48(&exact), exact);

        // Test shorter data
        let short = vec![0x42u8; 10];
        let padded = pad_to_48(&short);
        assert_eq!(&padded[..10], &short[..]);
        assert_eq!(&padded[10..], &[0u8; 38]);

        // Test longer data (truncated)
        let long = vec![0x42u8; 60];
        let padded = pad_to_48(&long);
        assert_eq!(&padded[..], &[0x42u8; 48]);

        // Test empty data
        let empty = vec![];
        let padded = pad_to_48(&empty);
        assert_eq!(padded, [0u8; 48]);
    }

    #[test]
    fn test_rtmr_state_get() {
        let state = RtmrState::new([1u8; 48], [2u8; 48], [3u8; 48], [4u8; 48]);

        assert_eq!(state.get(0), Some(&[1u8; 48]));
        assert_eq!(state.get(1), Some(&[2u8; 48]));
        assert_eq!(state.get(2), Some(&[3u8; 48]));
        assert_eq!(state.get(3), Some(&[4u8; 48]));
        assert_eq!(state.get(4), None);
    }

    #[test]
    fn test_td_report_rtmr_extraction() {
        // Create a mock TD report with known RTMR values
        let mut report = TdReport {
            report_mac: unsafe { std::mem::zeroed() },
            tee_tcb_info: [0; 239],
            reserved: [0; 17],
            tdinfo: TdInfo {
                attr: [0; 8],
                xfam: 0,
                mrtd: [0; 6],
                mrconfigid: [0; 48],
                mrowner: [0; 6],
                mrownerconfig: [0; 6],
                rtmr: [0; 24],
                reserved: [0; 14],
            },
        };

        // Set RTMR0 to a known pattern (6 u64s = 48 bytes)
        for i in 0..6 {
            report.tdinfo.rtmr[i] = 0x1111111111111111u64 + i as u64;
        }

        let rtmr0 = report.get_rtmr(0);
        assert_eq!(rtmr0.len(), 48);

        // Verify the pattern
        for i in 0..6 {
            let expected = 0x1111111111111111u64 + i as u64;
            let start = i * 8;
            let end = start + 8;
            let actual = u64::from_le_bytes(rtmr0[start..end].try_into().unwrap());
            assert_eq!(actual, expected);
        }
    }
}
