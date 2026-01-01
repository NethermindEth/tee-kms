// Copyright (c) 2024 Nethermind
// Copyright (c) 2024 Intel Corporation
//
// SPDX-License-Identifier: Apache-2.0

//! TSM (Trusted Security Module) configfs interface for TDX attestation.
//!
//! This module provides a modern Linux kernel interface for generating
//! attestation reports through the configfs-tsm subsystem. This is the
//! preferred method for attestation on Linux 6.7+.
//!
//! The TSM interface is exposed at `/sys/kernel/config/tsm/report` and
//! supports multiple TEE types (TDX, SEV-SNP, ARM CCA).
//!
//! Reference: <https://docs.kernel.org/ABI/testing/configfs-tsm-report>

use crate::error::{Error, Result};
use std::path::{Path, PathBuf};
use std::str::FromStr;
use strum::EnumString;
use tempfile::tempdir_in;

/// Path to the TSM configfs directory.
const TSM_REPORT_PATH: &str = "/sys/kernel/config/tsm/report";

/// TEE platform provider types supported by TSM.
#[derive(PartialEq, Debug, EnumString)]
pub enum TsmProvider {
    /// ARM Confidential Compute Architecture
    #[strum(serialize = "arm_cca_guest\n")]
    Cca,

    /// Intel Trust Domain Extensions
    #[strum(serialize = "tdx_guest\n")]
    Tdx,

    /// AMD Secure Encrypted Virtualization
    #[strum(serialize = "sev_guest\n")]
    Sev,
}

/// Input data for attestation report generation.
pub enum TsmReportData {
    /// ARM CCA report data
    Cca(Vec<u8>),

    /// TDX report data (up to 64 bytes)
    Tdx(Vec<u8>),

    /// SEV report data with privilege level
    Sev(u8, Vec<u8>),
}

/// Handle to a TSM report generation instance.
///
/// Each instance represents a unique temporary directory in configfs
/// that is used for a single attestation report generation. The
/// directory is automatically cleaned up when this handle is dropped.
///
/// # Usage
///
/// ```no_run
/// use attestation::tsm::{TsmReportPath, TsmProvider, TsmReportData};
///
/// let tsm = TsmReportPath::new(TsmProvider::Tdx)?;
/// let report_data = vec![0u8; 64]; // Custom nonce/challenge
/// let quote = tsm.generate_report(TsmReportData::Tdx(report_data))?;
/// # Ok::<(), attestation::error::Error>(())
/// ```
pub struct TsmReportPath {
    path: PathBuf,
}

impl Drop for TsmReportPath {
    fn drop(&mut self) {
        if let Err(e) = std::fs::remove_dir(self.path.as_path()) {
            tracing::error!(
                path = %self.path.display(),
                error = %e,
                "Failed to remove TSM report directory"
            );
        }
    }
}

impl TsmReportPath {
    /// Create a new TSM report instance for the specified provider.
    ///
    /// This creates a temporary directory under `/sys/kernel/config/tsm/report`
    /// and verifies that the correct TEE provider is available.
    ///
    /// # Errors
    ///
    /// Returns an error if:
    /// - TSM configfs is not mounted
    /// - The requested provider is not available
    /// - Permission denied (requires root/CAP_DAC_OVERRIDE)
    pub fn new(provider: TsmProvider) -> Result<Self> {
        if !Path::new(TSM_REPORT_PATH).exists() {
            return Err(Error::TsmAccess(
                "TSM configfs not available (kernel 6.7+ required)".to_string(),
            ));
        }

        let temp_dir = tempdir_in(TSM_REPORT_PATH)
            .map_err(|e| Error::TsmAccess(format!("Failed to create TSM report dir: {e}")))?;

        // tempfile's Drop implementation doesn't work with configfs,
        // so we need to manually manage the directory lifetime.
        let path = temp_dir.keep();

        // Verify that the correct provider is available
        Self::check_provider(&path, provider)?;

        Ok(Self { path })
    }

    /// Generate an attestation report with the provided data.
    ///
    /// The report data is written to the configfs `inblob` file, which
    /// triggers the kernel to generate a quote. The quote is then read
    /// from the `outblob` file.
    ///
    /// # Arguments
    ///
    /// * `data` - Provider-specific report data to embed in the quote
    ///
    /// # Returns
    ///
    /// Raw quote bytes on success.
    ///
    /// # Errors
    ///
    /// Returns an error if:
    /// - Report data is empty
    /// - Write to inblob fails
    /// - Read from outblob fails
    /// - Race condition detected (generation count > 1)
    pub fn generate_report(&self, data: TsmReportData) -> Result<Vec<u8>> {
        let report_path = self.path.as_path();

        // Extract the actual report data bytes and handle provider-specific setup
        let report_data = match data {
            TsmReportData::Cca(inblob) => inblob,
            TsmReportData::Tdx(inblob) => inblob,
            TsmReportData::Sev(privlevel, inblob) => {
                // SEV requires setting the privilege level before report generation
                std::fs::write(report_path.join("privlevel"), vec![privlevel])
                    .map_err(|e| Error::TsmAccess(format!("Failed to write privlevel: {e}")))?;
                inblob
            }
        };

        if report_data.is_empty() {
            return Err(Error::InvalidReportData(
                "Report data cannot be empty".to_string(),
            ));
        }

        // Write report data to trigger quote generation
        std::fs::write(report_path.join("inblob"), report_data)
            .map_err(|e| Error::TsmAccess(format!("Failed to write inblob: {e}")))?;

        // Read the generated quote
        let quote = std::fs::read(report_path.join("outblob"))
            .map_err(|e| Error::QuoteGeneration(format!("Failed to read outblob: {e}")))?;

        // Verify no race condition occurred (someone else using same directory)
        Self::check_generation_count(report_path)?;

        if quote.is_empty() {
            return Err(Error::QuoteGeneration(
                "Generated quote is empty".to_string(),
            ));
        }

        Ok(quote)
    }

    /// Read supplemental data from the attestation report.
    ///
    /// Some providers include additional data in the `auxblob` file,
    /// such as certificate chains or collateral data.
    pub fn supplemental_data(&self) -> Result<Vec<u8>> {
        let report_path = self.path.as_path();

        let aux = std::fs::read(report_path.join("auxblob"))
            .map_err(|e| Error::TsmAccess(format!("Failed to read auxblob: {e}")))?;

        Self::check_generation_count(report_path)?;

        Ok(aux)
    }

    /// Verify that the correct TEE provider is available.
    ///
    /// Reads the `provider` file in configfs and checks that it matches
    /// the requested provider type.
    fn check_provider(report_path: &Path, wanted: TsmProvider) -> Result<()> {
        let provider_str = std::fs::read_to_string(report_path.join("provider"))
            .map_err(|e| Error::TsmAccess(format!("Failed to read provider attribute: {e}")))?;

        let provider = TsmProvider::from_str(&provider_str).map_err(|_| {
            Error::TsmAccess(format!("Unknown TEE provider: {}", provider_str.trim()))
        })?;

        if provider != wanted {
            return Err(Error::TsmAccess(format!(
                "Wrong TEE provider: expected {:?}, got {:?}",
                wanted, provider
            )));
        }

        Ok(())
    }

    /// Check for race conditions in report generation.
    ///
    /// The `generation` file contains a counter that increments each time
    /// the inblob is written. We expect it to be 1 for our single write.
    /// A value > 1 indicates another process used our temporary directory.
    fn check_generation_count(report_path: &Path) -> Result<()> {
        let generation_str = std::fs::read_to_string(report_path.join("generation"))
            .map_err(|e| Error::TsmAccess(format!("Failed to read generation attribute: {e}")))?;

        let generation: u32 = generation_str
            .trim()
            .parse()
            .map_err(|e| Error::TsmAccess(format!("Failed to parse generation count: {e}")))?;

        if generation > 1 {
            return Err(Error::TsmAccess(format!(
                "Race condition detected: generation count is {}, expected 1",
                generation
            )));
        }

        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Test TSM provider enum parsing from kernel format
    #[test]
    fn test_provider_parsing() {
        assert_eq!(
            TsmProvider::from_str("tdx_guest\n").unwrap(),
            TsmProvider::Tdx
        );
        assert_eq!(
            TsmProvider::from_str("sev_guest\n").unwrap(),
            TsmProvider::Sev
        );
        assert_eq!(
            TsmProvider::from_str("arm_cca_guest\n").unwrap(),
            TsmProvider::Cca
        );
        assert!(TsmProvider::from_str("invalid_provider\n").is_err());
    }

    /// Test provider verification logic (using mock filesystem)
    #[test]
    fn test_provider_verification() {
        let temp_dir = tempfile::tempdir().unwrap();
        let path = temp_dir.path();

        // Test correct provider
        std::fs::write(path.join("provider"), "tdx_guest\n").unwrap();
        assert!(TsmReportPath::check_provider(path, TsmProvider::Tdx).is_ok());

        // Test wrong provider
        assert!(TsmReportPath::check_provider(path, TsmProvider::Sev).is_err());

        // Test unknown provider
        std::fs::write(path.join("provider"), "unknown\n").unwrap();
        assert!(TsmReportPath::check_provider(path, TsmProvider::Tdx).is_err());
    }

    /// Test generation count race detection
    #[test]
    fn test_generation_count_check() {
        let temp_dir = tempfile::tempdir().unwrap();
        let path = temp_dir.path();

        // Generation count of 1 is valid
        std::fs::write(path.join("generation"), "1\n").unwrap();
        assert!(TsmReportPath::check_generation_count(path).is_ok());

        // Generation count > 1 indicates race condition
        std::fs::write(path.join("generation"), "2\n").unwrap();
        assert!(TsmReportPath::check_generation_count(path).is_err());

        // Invalid generation count
        std::fs::write(path.join("generation"), "invalid\n").unwrap();
        assert!(TsmReportPath::check_generation_count(path).is_err());
    }
}
