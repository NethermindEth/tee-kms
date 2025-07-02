// Copyright (c) 2024 Intel Corporation
//
// SPDX-License-Identifier: Apache-2.0
//

use std::path::{Path, PathBuf};
use std::str::FromStr;
use strum::EnumString;
use tempfile::tempdir_in;
use thiserror::Error;

const TSM_REPORT_PATH: &str = "/sys/kernel/config/tsm/report";

#[derive(Error, Debug)]
pub enum TsmReportError {
    #[error("Failed to access TSM Report path")]
    NoTsmReports,
    #[error("Failed to create TSM Report path instance: {0}")]
    Open(#[from] std::io::Error),
    #[error("Failed to access TSM Report attribute: {0} ({1})")]
    Access(&'static str, #[source] std::io::Error),
    #[error("Failed to parse TSM Report attribute 'generation': {0}")]
    Parse(#[source] std::num::ParseIntError),
    #[error("Failed to open TSM Report path: missing provider {0:?} (provider={1:?})")]
    MissingProvider(TsmReportProvider, TsmReportProvider),
    #[error("Failed to open TSM Report path: unknown provider ({0})")]
    UnknownProvider(#[from] strum::ParseError),
    #[error("Failed to generate TSM Report: inblob write conflict (generation={0}, expected 1)")]
    InblobConflict(u32),
    #[error("Failed to generate TSM Report: missing inblob (len=0)")]
    InblobLen,
}

#[derive(PartialEq, Debug, EnumString)]
pub enum TsmReportProvider {
    #[strum(serialize = "arm_cca_guest\n")]
    Cca,
    #[strum(serialize = "tdx_guest\n")]
    Tdx,
    #[strum(serialize = "sev_guest\n")]
    Sev,
}

pub enum TsmReportData {
    Cca(Vec<u8>),
    Tdx(Vec<u8>),
    Sev(u8, Vec<u8>),
}

/// TsmReportPath instance represents a unique path on ConfigFS
/// provided by the TSM_REPORT attestation ABI. Currently, each
/// instance is a one-shot attestation request and the path is
/// automatically removed when the instance goes out of scope.
pub struct TsmReportPath {
    path: PathBuf,
}

impl Drop for TsmReportPath {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir(self.path.as_path())
            .map_err(|e| log::error!("Failed to remove TSM Report directory: {e}"));
    }
}

impl TsmReportPath {
    pub fn new(wanted: TsmReportProvider) -> Result<Self, TsmReportError> {
        if !Path::new(TSM_REPORT_PATH).exists() {
            return Err(TsmReportError::NoTsmReports);
        }

        let p = tempdir_in(TSM_REPORT_PATH).map_err(TsmReportError::Open)?;

        // Remove the Drop set by tempdir_in() since it errors on ConfigFS
        // and leaks the created path. We implement our own Drop that removes the
        // path (rmdir way) when TsmReportPath instance goes out of scope.
        let path = p.keep();

        check_tsm_report_provider(path.as_path(), wanted).inspect_err(|_| {
            let _ = std::fs::remove_dir(path.as_path());
        })?;

        Ok(Self { path })
    }
    
    pub fn attestation_report(
        &self,
        provider_data: TsmReportData,
    ) -> Result<Vec<u8>, TsmReportError> {
        let report_path = self.path.as_path();

        let report_data = match provider_data {
            TsmReportData::Cca(inblob) => inblob,
            TsmReportData::Tdx(inblob) => inblob,
            TsmReportData::Sev(privlevel, inblob) => {
                // TODO: untested
                std::fs::write(report_path.join("privlevel"), vec![privlevel])
                    .map_err(|e| TsmReportError::Access("privlevel", e))?;
                inblob
            }
        };

        if report_data.is_empty() {
            return Err(TsmReportError::InblobLen);
        }

        std::fs::write(report_path.join("inblob"), report_data)
            .map_err(|e| TsmReportError::Access("inblob", e))?;

        let q = std::fs::read(report_path.join("outblob"))
            .map_err(|e| TsmReportError::Access("outblob", e))?;

        check_inblob_write_race(report_path)?;

        Ok(q)
    }
    
    pub fn supplemental_data(&self) -> Result<Vec<u8>, TsmReportError> {
        let report_path = self.path.as_path();

        let aux = std::fs::read(report_path.join("auxblob"))
            .map_err(|e| TsmReportError::Access("auxblob", e))?;

        check_inblob_write_race(report_path)?;

        Ok(aux)
    }
}

/// check_inblob_write_race checks that the returned outblob/auxblob
/// matches the quote generation request originally triggered when
/// inblob was written by the TsmReportPath instance. It prevents
/// the race condition that someone else could use the same temporary
/// directory to generate a quote.
fn check_inblob_write_race(report_path: &Path) -> Result<(), TsmReportError> {
    let g = std::fs::read_to_string(report_path.join("generation"))
        .map_err(|e| TsmReportError::Access("generation", e))?;

    let generation = g
        .trim_matches('\n')
        .to_string()
        .parse::<u32>()
        .map_err(TsmReportError::Parse)?;

    if generation > 1 {
        return Err(TsmReportError::InblobConflict(generation));
    }

    Ok(())
}

/// check_tsm_report_provider checks that the TEE is
/// the requested TsmReportProvider.
fn check_tsm_report_provider(
    report_path: &Path,
    wanted: TsmReportProvider,
) -> Result<(), TsmReportError> {
    let report_provider = std::fs::read_to_string(report_path.join("provider"))
        .map_err(|e| TsmReportError::Access("provider", e))?;

    match TsmReportProvider::from_str(&report_provider) {
        Ok(provider) => {
            if provider == wanted {
                Ok(())
            } else {
                Err(TsmReportError::MissingProvider(wanted, provider))
            }
        }
        Err(e) => Err(TsmReportError::UnknownProvider(e)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_tsm_report_provider_valid() {
        let tsm_dir = tempfile::tempdir().unwrap();
        std::fs::write(tsm_dir.path().join("provider"), "tdx_guest\n").unwrap();
        
        assert!(check_tsm_report_provider(tsm_dir.path(), TsmReportProvider::Tdx).is_ok());
    }

    #[test]
    fn test_tsm_report_provider_invalid() {
        let tsm_dir = tempfile::tempdir().unwrap();
        std::fs::write(tsm_dir.path().join("provider"), "sev_guest\n").unwrap();
        
        assert!(check_tsm_report_provider(tsm_dir.path(), TsmReportProvider::Tdx).is_err());
    }

    #[test]
    fn test_tsm_report_provider_unknown() {
        let tsm_dir = tempfile::tempdir().unwrap();
        std::fs::write(tsm_dir.path().join("provider"), "foo_guest\n").unwrap();
        
        assert!(check_tsm_report_provider(tsm_dir.path(), TsmReportProvider::Tdx).is_err());
    }

    #[test]
    fn test_inblob_write_race_ok() {
        let tsm_dir = tempfile::tempdir().unwrap();
        std::fs::write(tsm_dir.path().join("generation"), "1\n").unwrap();
        
        assert!(check_inblob_write_race(tsm_dir.path()).is_ok());
    }

    #[test]
    fn test_inblob_write_race_conflict() {
        let tsm_dir = tempfile::tempdir().unwrap();
        std::fs::write(tsm_dir.path().join("generation"), "2\n").unwrap();
        
        assert!(check_inblob_write_race(tsm_dir.path()).is_err());
    }

    #[test]
    fn test_inblob_write_race_parse_error() {
        let tsm_dir = tempfile::tempdir().unwrap();
        std::fs::write(tsm_dir.path().join("generation"), "parseerror\n").unwrap();
        
        assert!(check_inblob_write_race(tsm_dir.path()).is_err());
    }

    #[test]
    fn test_tsm_report_provider_cases() {
        let test_cases = [
            ("provider", "tdx_guest\n", false),
            ("provider", "sev_guest\n", true),
            ("provider", "foo_guest\n", true),
        ];

        for (file, file_data, expect_error) in test_cases {
            let tsm_dir = tempfile::tempdir().unwrap();
            std::fs::write(tsm_dir.path().join(file), file_data).unwrap();
            
            let result = check_tsm_report_provider(tsm_dir.path(), TsmReportProvider::Tdx);
            assert_eq!(expect_error, result.is_err(), 
                "Failed for case: file={}, data={}, expect_error={}", file, file_data, expect_error);
        }
    }

    #[test]
    fn test_tsm_report_generation_cases() {
        let test_cases = [
            ("generation", "1\n", false),
            ("generation", "2\n", true),
            ("generation", "parseerror\n", true),
        ];

        for (file, file_data, expect_error) in test_cases {
            let tsm_dir = tempfile::tempdir().unwrap();
            std::fs::write(tsm_dir.path().join(file), file_data).unwrap();
            
            let result = check_inblob_write_race(tsm_dir.path());
            assert_eq!(expect_error, result.is_err(), 
                "Failed for case: file={}, data={}, expect_error={}", file, file_data, expect_error);
        }
    }

    #[test]
    fn test_tsm_report_provider_enum_parsing() {
        use std::str::FromStr;
        
        // Test valid providers
        assert_eq!(TsmReportProvider::from_str("tdx_guest\n").unwrap(), TsmReportProvider::Tdx);
        assert_eq!(TsmReportProvider::from_str("sev_guest\n").unwrap(), TsmReportProvider::Sev);
        assert_eq!(TsmReportProvider::from_str("arm_cca_guest\n").unwrap(), TsmReportProvider::Cca);
        
        // Test invalid provider
        assert!(TsmReportProvider::from_str("invalid_guest\n").is_err());
        assert!(TsmReportProvider::from_str("").is_err());
    }

    #[test]
    fn test_tsm_report_data_variants() {
        let tdx_data = vec![0x01, 0x02, 0x03];
        let sev_data = vec![0x04, 0x05, 0x06];
        let cca_data = vec![0x07, 0x08, 0x09];
        
        let tdx_report_data = TsmReportData::Tdx(tdx_data.clone());
        let sev_report_data = TsmReportData::Sev(1, sev_data.clone());
        let cca_report_data = TsmReportData::Cca(cca_data.clone());
        
        // Test that we can create different variants
        match tdx_report_data {
            TsmReportData::Tdx(data) => assert_eq!(data, tdx_data),
            _ => panic!("Expected TDX variant"),
        }
        
        match sev_report_data {
            TsmReportData::Sev(level, data) => {
                assert_eq!(level, 1);
                assert_eq!(data, sev_data);
            },
            _ => panic!("Expected SEV variant"),
        }
        
        match cca_report_data {
            TsmReportData::Cca(data) => assert_eq!(data, cca_data),
            _ => panic!("Expected CCA variant"),
        }
    }

    #[test]
    fn test_tsm_report_error_types() {
        // Test different error types
        let no_tsm_error = TsmReportError::NoTsmReports;
        assert!(no_tsm_error.to_string().contains("Failed to access TSM Report path"));
        
        let inblob_len_error = TsmReportError::InblobLen;
        assert!(inblob_len_error.to_string().contains("missing inblob"));
        
        let conflict_error = TsmReportError::InblobConflict(5);
        assert!(conflict_error.to_string().contains("generation=5"));
        
        let missing_provider_error = TsmReportError::MissingProvider(
            TsmReportProvider::Tdx, 
            TsmReportProvider::Sev
        );
        assert!(missing_provider_error.to_string().contains("missing provider"));
    }

    #[test]
    fn test_generation_parsing_edge_cases() {
        let tsm_dir = tempfile::tempdir().unwrap();
        
        // Test generation 0 (should be OK)
        std::fs::write(tsm_dir.path().join("generation"), "0\n").unwrap();
        assert!(check_inblob_write_race(tsm_dir.path()).is_ok());
        
        // Test generation 1 (should be OK)
        std::fs::write(tsm_dir.path().join("generation"), "1\n").unwrap();
        assert!(check_inblob_write_race(tsm_dir.path()).is_ok());
        
        // Test generation > 1 (should fail)
        for gen in [2, 3, 10, 100] {
            std::fs::write(tsm_dir.path().join("generation"), format!("{}\n", gen)).unwrap();
            assert!(check_inblob_write_race(tsm_dir.path()).is_err());
        }
        
        // Test empty file
        std::fs::write(tsm_dir.path().join("generation"), "").unwrap();
        assert!(check_inblob_write_race(tsm_dir.path()).is_err());
        
        // Test whitespace handling
        std::fs::write(tsm_dir.path().join("generation"), "  1  \n").unwrap();
        assert!(check_inblob_write_race(tsm_dir.path()).is_err()); // Should fail due to spaces
    }

    #[test]
    fn test_provider_matching_edge_cases() {
        let tsm_dir = tempfile::tempdir().unwrap();
        
        // Test exact match
        std::fs::write(tsm_dir.path().join("provider"), "tdx_guest\n").unwrap();
        assert!(check_tsm_report_provider(tsm_dir.path(), TsmReportProvider::Tdx).is_ok());
        
        // Test case sensitivity
        std::fs::write(tsm_dir.path().join("provider"), "TDX_GUEST\n").unwrap();
        assert!(check_tsm_report_provider(tsm_dir.path(), TsmReportProvider::Tdx).is_err());
        
        // Test without newline
        std::fs::write(tsm_dir.path().join("provider"), "tdx_guest").unwrap();
        assert!(check_tsm_report_provider(tsm_dir.path(), TsmReportProvider::Tdx).is_err());
        
        // Test with extra whitespace
        std::fs::write(tsm_dir.path().join("provider"), " tdx_guest \n").unwrap();
        assert!(check_tsm_report_provider(tsm_dir.path(), TsmReportProvider::Tdx).is_err());
        
        // Test empty provider file
        std::fs::write(tsm_dir.path().join("provider"), "").unwrap();
        assert!(check_tsm_report_provider(tsm_dir.path(), TsmReportProvider::Tdx).is_err());
    }

    #[test]
    fn test_tsm_report_path_creation_simulation() {
        // Test TSM report path creation when TSM is not available
        // This should fail in most test environments
        let result = TsmReportPath::new(TsmReportProvider::Tdx);
        
        // Should fail because /sys/kernel/config/tsm/report doesn't exist in test env
        assert!(result.is_err());
        if let Err(e) = result {
            assert!(matches!(e, TsmReportError::NoTsmReports));
        }
    }

    #[test]
    fn test_missing_files_handling() {
        let tsm_dir = tempfile::tempdir().unwrap();
        
        // Test missing provider file
        let result = check_tsm_report_provider(tsm_dir.path(), TsmReportProvider::Tdx);
        assert!(result.is_err());
        
        // Test missing generation file
        let result = check_inblob_write_race(tsm_dir.path());
        assert!(result.is_err());
    }
}