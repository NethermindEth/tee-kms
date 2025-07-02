// Copyright (c) 2023 Alibaba Cloud
// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

use crate::error::VerificationError;
use anyhow::{bail, Result};
use core::fmt;
use scroll::Pread;

pub const QUOTE_HEADER_SIZE: usize = 48;

/// The quote header. It is designed to compatible with earlier versions of the quote.
#[repr(C)]
#[derive(Debug, Pread)]
pub struct QuoteHeader {
    ///< 0:  The version this quote structure.
    pub version: [u8; 2],
    ///< 2:  sgx_attestation_algorithm_id_t.  Describes the type of signature in the signature_data[] field.
    pub att_key_type: [u8; 2],
    ///< 4:  Type of Trusted Execution Environment for which the Quote has been generated.
    ///      Supported values: 0 (SGX), 0x81(TDX)
    pub tee_type: [u8; 4],
    ///< 8:  Reserved field.
    pub reserved: [u8; 4],
    ///< 12: Unique identifier of QE Vendor.
    pub vendor_id: [u8; 16],
    ///< 28: Custom attestation key owner data.
    pub user_data: [u8; 20],
}

impl fmt::Display for QuoteHeader {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(
            f,
            "Quote Header:
            \n\tVersion:\n\t{:X?}
            \n\tAttestation Signature Key Type:\n\t{:X?}
            \n\tTEE Type:\n\t{:X?}
            \n\tReserved:\n\t{:X?}
            \n\tVendor ID:\n\t{:X?}
            \n\tUser Data:\n\t{:X?}\n",
            hex::encode(self.version),
            hex::encode(self.att_key_type),
            hex::encode(self.tee_type),
            hex::encode(self.reserved),
            hex::encode(self.vendor_id),
            hex::encode(self.user_data)
        )
    }
}

/// SGX Report2 body
#[repr(C)]
#[derive(Debug, Pread)]
pub struct ReportBody2 {
    ///<  0:  TEE_TCB_SVN Array
    pub tcb_svn: [u8; 16],
    ///< 16:  Measurement of the SEAM module
    pub mr_seam: [u8; 48],
    ///< 64:  Measurement of a 3rd party SEAM module's signer (SHA384 hash).
    ///       The value is 0'ed for Intel SEAM module
    pub mrsigner_seam: [u8; 48],
    ///< 112: MBZ: TDX 1.0
    pub seam_attributes: [u8; 8],
    ///< 120: TD's attributes
    pub td_attributes: [u8; 8],
    ///< 128: TD's XFAM
    pub xfam: [u8; 8],
    ///< 136: Measurement of the initial contents of the TD
    pub mr_td: [u8; 48],
    ///< 184: Software defined ID for non-owner-defined configuration on the guest TD. e.g., runtime or OS configuration
    pub mr_config_id: [u8; 48],
    ///< 232: Software defined ID for the guest TD's owner
    pub mr_owner: [u8; 48],
    ///< 280: Software defined ID for owner-defined configuration of the guest TD, e.g., specific to the workload rather than the runtime or OS
    pub mr_owner_config: [u8; 48],
    ///< 328: Array of 4(TDX1: NUM_RTMRS is 4) runtime extendable measurement registers
    pub rtmr_0: [u8; 48],
    pub rtmr_1: [u8; 48],
    pub rtmr_2: [u8; 48],
    pub rtmr_3: [u8; 48],
    ///< 520: Additional report data
    pub report_data: [u8; 64],
}

impl fmt::Display for ReportBody2 {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(
            f,
            "Report Body:
            \n\tTCB SVN:\n\t{:X?}
            \n\tMRSEAM:\n\t{:X?}
            \n\tMRSIGNER_SEAM:\n\t{:X?}
            \n\tSEAM Attributes:\n\t{:X?}
            \n\tTD Attributes:\n\t{:X?}
            \n\tTD XFAM:\n\t{:X?}
            \n\tMRTD:\n\t{:X?}
            \n\tMRCONFIG ID:\n\t{:X?}
            \n\tMROWNER:\n\t{:X?}
            \n\tMROWNER_CONFIG:\n\t{:X?}
            \n\tRTMR[0]:\n\t{:X?}
            \n\tRTMR[1]:\n\t{:X?}
            \n\tRTMR[2]:\n\t{:X?}
            \n\tRTMR[3]:\n\t{:X?}
            \n\tReport Data:\n\t{:X?}",
            hex::encode(self.tcb_svn),
            hex::encode(self.mr_seam),
            hex::encode(self.mrsigner_seam),
            hex::encode(self.seam_attributes),
            hex::encode(self.td_attributes),
            hex::encode(self.xfam),
            hex::encode(self.mr_td),
            hex::encode(self.mr_config_id),
            hex::encode(self.mr_owner),
            hex::encode(self.mr_owner_config),
            hex::encode(self.rtmr_0),
            hex::encode(self.rtmr_1),
            hex::encode(self.rtmr_2),
            hex::encode(self.rtmr_3),
            hex::encode(self.report_data)
        )
    }
}

/// SGX Report2 body for quote v5
#[repr(C)]
#[derive(Debug, Pread)]
pub struct ReportBody2v15 {
    ///<  0:  TEE_TCB_SVN Array
    pub tcb_svn: [u8; 16],
    ///< 16:  Measurement of the SEAM module
    pub mr_seam: [u8; 48],
    ///< 64:  Measurement of a 3rd party SEAM module's signer (SHA384 hash).
    ///       The value is 0'ed for Intel SEAM module
    pub mrsigner_seam: [u8; 48],
    ///< 112: MBZ: TDX 1.0
    pub seam_attributes: [u8; 8],
    ///< 120: TD's attributes
    pub td_attributes: [u8; 8],
    ///< 128: TD's XFAM
    pub xfam: [u8; 8],
    ///< 136: Measurement of the initial contents of the TD
    pub mr_td: [u8; 48],
    ///< 184: Software defined ID for non-owner-defined configuration on
    /// the guest TD. e.g., runtime or OS configuration
    pub mr_config_id: [u8; 48],
    ///< 232: Software defined ID for the guest TD's owner
    pub mr_owner: [u8; 48],
    ///< 280: Software defined ID for owner-defined configuration of the
    /// guest TD, e.g., specific to the workload rather than the runtime or OS
    pub mr_owner_config: [u8; 48],
    ///< 328: Array of 4(TDX1: NUM_RTMRS is 4) runtime extendable
    /// measurement registers
    pub rtmr_0: [u8; 48],
    pub rtmr_1: [u8; 48],
    pub rtmr_2: [u8; 48],
    pub rtmr_3: [u8; 48],
    ///< 520: Additional report data
    pub report_data: [u8; 64],
    ///< 584: Array of TEE TCB SVNs (for TD preserving).
    pub tee_tcb_svn2: [u8; 16],
    ///< 600: If is one or more bound or pre-bound service TDs, SERVTD_HASH is
    /// the SHA384 hash of the TDINFO_STRUCTs of those service TDs bound.
    /// Else, SERVTD_HASH is 0.
    pub mr_servicetd: [u8; 48],
}

impl fmt::Display for ReportBody2v15 {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(
            f,
            "Report Body:
            \n\tTCB SVN:\n\t{:X?}
            \n\tMRSEAM:\n\t{:X?}
            \n\tMRSIGNER_SEAM:\n\t{:X?}
            \n\tSEAM Attributes:\n\t{:X?}
            \n\tTD Attributes:\n\t{:X?}
            \n\tTD XFAM:\n\t{:X?}
            \n\tMRTD:\n\t{:X?}
            \n\tMRCONFIG ID:\n\t{:X?}
            \n\tMROWNER:\n\t{:X?}
            \n\tMROWNER_CONFIG:\n\t{:X?}
            \n\tRTMR[0]:\n\t{:X?}
            \n\tRTMR[1]:\n\t{:X?}
            \n\tRTMR[2]:\n\t{:X?}
            \n\tRTMR[3]:\n\t{:X?}
            \n\tReport Data:\n\t{:X?}
            \n\tTEE TCB SVN2:\n\t{:X?}
            \n\tMR SERVICETD:\n\t{:X?}",
            hex::encode(self.tcb_svn),
            hex::encode(self.mr_seam),
            hex::encode(self.mrsigner_seam),
            hex::encode(self.seam_attributes),
            hex::encode(self.td_attributes),
            hex::encode(self.xfam),
            hex::encode(self.mr_td),
            hex::encode(self.mr_config_id),
            hex::encode(self.mr_owner),
            hex::encode(self.mr_owner_config),
            hex::encode(self.rtmr_0),
            hex::encode(self.rtmr_1),
            hex::encode(self.rtmr_2),
            hex::encode(self.rtmr_3),
            hex::encode(self.report_data),
            hex::encode(self.tee_tcb_svn2),
            hex::encode(self.mr_servicetd)
        )
    }
}

#[repr(u16)]
#[derive(Debug)]
pub enum QuoteV5Type {
    TDX10 = 2,
    TDX15 = 3,
}

impl fmt::Display for QuoteV5Type {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        match self {
            QuoteV5Type::TDX10 => writeln!(f, "Quote v5 Type: TDX 1.0"),
            QuoteV5Type::TDX15 => writeln!(f, "Quote v5 Type: TDX 1.5"),
        }
    }
}

impl QuoteV5Type {
    pub fn from_bytes(bytes: &[u8]) -> Result<Self> {
        if bytes.len() < 2 {
            bail!("parse QuoteV5 Type failed. Bytes length < 2 bytes");
        }
        let mut r#type: [u8; 2] = [0; 2];
        r#type.copy_from_slice(&bytes[0..2]);
        let r#type = u16::from_le_bytes(r#type);
        let r#type = match r#type {
            2 => QuoteV5Type::TDX10,
            3 => QuoteV5Type::TDX15,
            others => bail!("parse QuoteV5 Type failed. {others} not defined."),
        };

        Ok(r#type)
    }

    pub fn as_bytes(&self) -> [u8; 2] {
        // The unsafe here is ok as it is marked as repr(u16)
        unsafe {
            let raw_value: u16 = *(self as *const QuoteV5Type as *const u16);
            raw_value.to_ne_bytes()
        }
    }
}

pub enum QuoteV5Body {
    Tdx10(ReportBody2),
    Tdx15(ReportBody2v15),
}

impl fmt::Display for QuoteV5Body {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        match self {
            QuoteV5Body::Tdx10(body) => write!(f, "{}", body),
            QuoteV5Body::Tdx15(body) => write!(f, "{}", body),
        }
    }
}

pub enum Quote {
    /// TD Quote Payload(Version 4)
    /// First 632 bytes of TD Quote
    /// Excluding the signature data attached at the end of the Quote.
    ///
    /// Refer to: https://github.com/intel/SGXDataCenterAttestationPrimitives/blob/master/QuoteGeneration/quote_wrapper/common/inc/sgx_quote_4.h#L141
    V4 {
        header: QuoteHeader,
        body: ReportBody2,
    },

    /// TD Quote Payload(Version 5)
    /// First 638 bytes of TD Quote
    /// Excluding the signature data attached at the end of the Quote.
    ///
    /// Refer to: https://github.com/intel/SGXDataCenterAttestationPrimitives/blob/master/QuoteGeneration/quote_wrapper/common/inc/sgx_quote_5.h#L106
    V5 {
        header: QuoteHeader,
        r#type: QuoteV5Type,
        size: [u8; 4],
        body: QuoteV5Body,
    },
}

macro_rules! body_field {
    ($r: ident) => {
        pub fn $r(&self) -> &[u8] {
            match self {
                Quote::V4 { body, .. } => &body.$r,
                Quote::V5 { body, .. } => match body {
                    QuoteV5Body::Tdx10(body) => &body.$r,
                    QuoteV5Body::Tdx15(body) => &body.$r,
                },
            }
        }
    };
}

impl Quote {
    body_field!(report_data);
    body_field!(mr_config_id);
    body_field!(rtmr_0);
    body_field!(rtmr_1);
    body_field!(rtmr_2);
    body_field!(rtmr_3);
    body_field!(td_attributes);
}

impl fmt::Display for Quote {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        match self {
            Quote::V4 { header, body } => write!(f, "TD Quote (V4):\n{header}\n{body}\n"),
            Quote::V5 {
                header,
                r#type,
                size,
                body,
            } => write!(
                f,
                "TD Quote (V5):\n{header}\n{type}\n{}\n{body}\n",
                hex::encode(size)
            ),
        }
    }
}

pub fn parse_tdx_quote(quote_bin: &[u8]) -> Result<Quote, VerificationError> {
    if quote_bin.len() < QUOTE_HEADER_SIZE {
        return Err(VerificationError::QuoteParsingFailed(
            format!("Quote too short: {} bytes, expected at least {}", quote_bin.len(), QUOTE_HEADER_SIZE)
        ));
    }

    let quote_header = &quote_bin[..QUOTE_HEADER_SIZE];
    let header = quote_header
        .pread::<QuoteHeader>(0)
        .map_err(|e| VerificationError::QuoteParsingFailed(format!("Parse TD quote header failed: {:?}", e)))?;

    match header.version {
        [4, 0] => {
            let required_size = QUOTE_HEADER_SIZE + std::mem::size_of::<ReportBody2>();
            if quote_bin.len() < required_size {
                return Err(VerificationError::QuoteParsingFailed(
                    format!("Quote v4 too short: {} bytes, expected at least {}", quote_bin.len(), required_size)
                ));
            }
            
            let body: ReportBody2 = quote_bin
                .pread::<ReportBody2>(QUOTE_HEADER_SIZE)
                .map_err(|e| VerificationError::QuoteParsingFailed(format!("Parse TD quote v4 body failed: {:?}", e)))?;
            Ok(Quote::V4 { header, body })
        }
        [5, 0] => {
            let type_offset = QUOTE_HEADER_SIZE;
            let type_size = std::mem::size_of::<QuoteV5Type>();
            let size_offset = type_offset + type_size;
            let size_size = std::mem::size_of::<[u8; 4]>();
            let body_offset = size_offset + size_size;
            
            if quote_bin.len() < body_offset {
                return Err(VerificationError::QuoteParsingFailed(
                    format!("Quote v5 header too short: {} bytes, expected at least {}", quote_bin.len(), body_offset)
                ));
            }
            
            let r#type = QuoteV5Type::from_bytes(
                &quote_bin[type_offset..type_offset + type_size],
            ).map_err(|e| VerificationError::QuoteParsingFailed(e.to_string()))?;
            
            let mut size: [u8; 4] = [0; 4];
            size.copy_from_slice(&quote_bin[size_offset..size_offset + size_size]);
            
            match r#type {
                QuoteV5Type::TDX10 => {
                    let required_size = body_offset + std::mem::size_of::<ReportBody2>();
                    if quote_bin.len() < required_size {
                        return Err(VerificationError::QuoteParsingFailed(
                            format!("Quote v5 TDX1.0 too short: {} bytes, expected at least {}", quote_bin.len(), required_size)
                        ));
                    }
                    
                    let body: ReportBody2 = quote_bin
                        .pread::<ReportBody2>(body_offset)
                        .map_err(|e| VerificationError::QuoteParsingFailed(format!("Parse TD quote v5 TDX1.0 body failed: {:?}", e)))?;
                    Ok(Quote::V5 {
                        header,
                        r#type,
                        size,
                        body: QuoteV5Body::Tdx10(body),
                    })
                }
                QuoteV5Type::TDX15 => {
                    let required_size = body_offset + std::mem::size_of::<ReportBody2v15>();
                    if quote_bin.len() < required_size {
                        return Err(VerificationError::QuoteParsingFailed(
                            format!("Quote v5 TDX1.5 too short: {} bytes, expected at least {}", quote_bin.len(), required_size)
                        ));
                    }
                    
                    let body: ReportBody2v15 = quote_bin
                        .pread::<ReportBody2v15>(body_offset)
                        .map_err(|e| VerificationError::QuoteParsingFailed(format!("Parse TD quote v5 TDX1.5 body failed: {:?}", e)))?;
                    Ok(Quote::V5 {
                        header,
                        r#type,
                        size,
                        body: QuoteV5Body::Tdx15(body),
                    })
                }
            }
        }
        _ => Err(VerificationError::QuoteParsingFailed(
            format!("Quote version not defined: {:?}", header.version)
        )),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn create_mock_quote_v4() -> Vec<u8> {
        let mut quote = vec![0u8; QUOTE_HEADER_SIZE + std::mem::size_of::<ReportBody2>()];
        
        // Set version to v4
        quote[0] = 4;
        quote[1] = 0;
        
        // Set TEE type to TDX (0x81)
        quote[4] = 0x81;
        quote[5] = 0x00;
        quote[6] = 0x00;
        quote[7] = 0x00;
        
        // Set attestation key type (ECDSA P256 = 0x0002)
        quote[2] = 0x02;
        quote[3] = 0x00;
        
        quote
    }

    fn create_mock_quote_v5_tdx10() -> Vec<u8> {
        let header_size = QUOTE_HEADER_SIZE;
        let type_size = std::mem::size_of::<QuoteV5Type>();
        let size_field_size = std::mem::size_of::<[u8; 4]>();
        let body_size = std::mem::size_of::<ReportBody2>();
        
        let mut quote = vec![0u8; header_size + type_size + size_field_size + body_size];
        
        // Set version to v5
        quote[0] = 5;
        quote[1] = 0;
        
        // Set TEE type to TDX (0x81)
        quote[4] = 0x81;
        quote[5] = 0x00;
        quote[6] = 0x00;
        quote[7] = 0x00;
        
        // Set attestation key type (ECDSA P256 = 0x0002)
        quote[2] = 0x02;
        quote[3] = 0x00;
        
        // Set quote v5 type to TDX 1.0 (2)
        quote[header_size] = 2;
        quote[header_size + 1] = 0;
        
        // Set size field
        let size_bytes = (body_size as u32).to_le_bytes();
        quote[header_size + type_size..header_size + type_size + 4].copy_from_slice(&size_bytes);
        
        quote
    }

    fn create_mock_quote_v5_tdx15() -> Vec<u8> {
        let header_size = QUOTE_HEADER_SIZE;
        let type_size = std::mem::size_of::<QuoteV5Type>();
        let size_field_size = std::mem::size_of::<[u8; 4]>();
        let body_size = std::mem::size_of::<ReportBody2v15>();
        
        let mut quote = vec![0u8; header_size + type_size + size_field_size + body_size];
        
        // Set version to v5
        quote[0] = 5;
        quote[1] = 0;
        
        // Set TEE type to TDX (0x81)
        quote[4] = 0x81;
        quote[5] = 0x00;
        quote[6] = 0x00;
        quote[7] = 0x00;
        
        // Set attestation key type (ECDSA P256 = 0x0002)
        quote[2] = 0x02;
        quote[3] = 0x00;
        
        // Set quote v5 type to TDX 1.5 (3)
        quote[header_size] = 3;
        quote[header_size + 1] = 0;
        
        // Set size field
        let size_bytes = (body_size as u32).to_le_bytes();
        quote[header_size + type_size..header_size + type_size + 4].copy_from_slice(&size_bytes);
        
        quote
    }

    #[test]
    fn test_parse_quote_v4() {
        let quote_bin = create_mock_quote_v4();
        let result = parse_tdx_quote(&quote_bin);
        
        assert!(result.is_ok());
        let quote = result.unwrap();
        
        match quote {
            Quote::V4 { header, body: _ } => {
                assert_eq!(header.version, [4, 0]);
                assert_eq!(header.tee_type, [0x81, 0x00, 0x00, 0x00]);
                assert_eq!(header.att_key_type, [0x02, 0x00]);
            }
            _ => panic!("Expected Quote::V4"),
        }
    }

    #[test]
    fn test_parse_quote_v5_tdx10() {
        let quote_bin = create_mock_quote_v5_tdx10();
        let result = parse_tdx_quote(&quote_bin);
        
        assert!(result.is_ok());
        let quote = result.unwrap();
        
        match quote {
            Quote::V5 { header, r#type, size: _, body } => {
                assert_eq!(header.version, [5, 0]);
                assert_eq!(header.tee_type, [0x81, 0x00, 0x00, 0x00]);
                assert_eq!(header.att_key_type, [0x02, 0x00]);
                
                match r#type {
                    QuoteV5Type::TDX10 => assert!(true),
                    _ => panic!("Expected TDX10 type"),
                }
                
                match body {
                    QuoteV5Body::Tdx10(_) => assert!(true),
                    _ => panic!("Expected Tdx10 body"),
                }
            }
            _ => panic!("Expected Quote::V5"),
        }
    }

    #[test]
    fn test_parse_quote_v5_tdx15() {
        let quote_bin = create_mock_quote_v5_tdx15();
        let result = parse_tdx_quote(&quote_bin);
        
        assert!(result.is_ok());
        let quote = result.unwrap();
        
        match quote {
            Quote::V5 { header, r#type, size: _, body } => {
                assert_eq!(header.version, [5, 0]);
                assert_eq!(header.tee_type, [0x81, 0x00, 0x00, 0x00]);
                assert_eq!(header.att_key_type, [0x02, 0x00]);
                
                match r#type {
                    QuoteV5Type::TDX15 => assert!(true),
                    _ => panic!("Expected TDX15 type"),
                }
                
                match body {
                    QuoteV5Body::Tdx15(_) => assert!(true),
                    _ => panic!("Expected Tdx15 body"),
                }
            }
            _ => panic!("Expected Quote::V5"),
        }
    }

    #[test]
    fn test_parse_quote_too_short() {
        let short_quote = vec![0u8; 10]; // Too short
        let result = parse_tdx_quote(&short_quote);
        
        assert!(result.is_err());
        if let Err(e) = result {
            assert!(e.to_string().contains("Quote too short"));
        }
    }

    #[test]
    fn test_parse_quote_invalid_version() {
        let mut quote = create_mock_quote_v4();
        quote[0] = 99; // Invalid version
        quote[1] = 0;
        
        let result = parse_tdx_quote(&quote);
        assert!(result.is_err());
        if let Err(e) = result {
            assert!(e.to_string().contains("Quote version not defined"));
        }
    }

    #[test]
    fn test_parse_quote_v5_invalid_type() {
        let mut quote = create_mock_quote_v5_tdx10();
        let header_size = QUOTE_HEADER_SIZE;
        quote[header_size] = 99; // Invalid type
        quote[header_size + 1] = 0;
        
        let result = parse_tdx_quote(&quote);
        assert!(result.is_err());
        if let Err(e) = result {
            assert!(e.to_string().contains("not defined"));
        }
    }

    #[test]
    fn test_quote_v5_type_from_bytes() {
        // Test valid types
        let tdx10_bytes = [2u8, 0u8];
        let result = QuoteV5Type::from_bytes(&tdx10_bytes);
        assert!(result.is_ok());
        match result.unwrap() {
            QuoteV5Type::TDX10 => assert!(true),
            _ => panic!("Expected TDX10"),
        }
        
        let tdx15_bytes = [3u8, 0u8];
        let result = QuoteV5Type::from_bytes(&tdx15_bytes);
        assert!(result.is_ok());
        match result.unwrap() {
            QuoteV5Type::TDX15 => assert!(true),
            _ => panic!("Expected TDX15"),
        }
        
        // Test invalid type
        let invalid_bytes = [99u8, 0u8];
        let result = QuoteV5Type::from_bytes(&invalid_bytes);
        assert!(result.is_err());
        
        // Test too short
        let short_bytes = [2u8];
        let result = QuoteV5Type::from_bytes(&short_bytes);
        assert!(result.is_err());
    }

    #[test]
    fn test_quote_v5_type_as_bytes() {
        let tdx10 = QuoteV5Type::TDX10;
        let bytes = tdx10.as_bytes();
        assert_eq!(bytes, [2u8, 0u8]);
        
        let tdx15 = QuoteV5Type::TDX15;
        let bytes = tdx15.as_bytes();
        assert_eq!(bytes, [3u8, 0u8]);
    }

    #[test]
    fn test_quote_body_field_accessors() {
        let quote_v4 = create_mock_quote_v4();
        let parsed_quote = parse_tdx_quote(&quote_v4).unwrap();
        
        // Test that we can access body fields
        let report_data = parsed_quote.report_data();
        assert_eq!(report_data.len(), 64);
        
        let mr_config_id = parsed_quote.mr_config_id();
        assert_eq!(mr_config_id.len(), 48);
        
        let rtmr_0 = parsed_quote.rtmr_0();
        assert_eq!(rtmr_0.len(), 48);
        
        let rtmr_1 = parsed_quote.rtmr_1();
        assert_eq!(rtmr_1.len(), 48);
        
        let rtmr_2 = parsed_quote.rtmr_2();
        assert_eq!(rtmr_2.len(), 48);
        
        let rtmr_3 = parsed_quote.rtmr_3();
        assert_eq!(rtmr_3.len(), 48);
        
        let td_attributes = parsed_quote.td_attributes();
        assert_eq!(td_attributes.len(), 8);
    }

    #[test]
    fn test_quote_display() {
        let quote_v4 = create_mock_quote_v4();
        let parsed_quote = parse_tdx_quote(&quote_v4).unwrap();
        
        let display_string = format!("{}", parsed_quote);
        assert!(display_string.contains("TD Quote (V4)"));
        assert!(display_string.contains("Quote Header"));
        assert!(display_string.contains("Report Body"));
    }

    #[test]
    fn test_quote_header_display() {
        let quote_v4 = create_mock_quote_v4();
        let parsed_quote = parse_tdx_quote(&quote_v4).unwrap();
        
        match parsed_quote {
            Quote::V4 { header, body: _ } => {
                let display_string = format!("{}", header);
                assert!(display_string.contains("Quote Header"));
                assert!(display_string.contains("Version"));
                assert!(display_string.contains("TEE Type"));
                assert!(display_string.contains("Attestation Signature Key Type"));
            }
            _ => panic!("Expected Quote::V4"),
        }
    }

    #[test]
    fn test_quote_body_display() {
        let quote_v4 = create_mock_quote_v4();
        let parsed_quote = parse_tdx_quote(&quote_v4).unwrap();
        
        match parsed_quote {
            Quote::V4 { header: _, body } => {
                let display_string = format!("{}", body);
                assert!(display_string.contains("Report Body"));
                assert!(display_string.contains("TCB SVN"));
                assert!(display_string.contains("RTMR[0]"));
                assert!(display_string.contains("RTMR[1]"));
                assert!(display_string.contains("RTMR[2]"));
                assert!(display_string.contains("RTMR[3]"));
                assert!(display_string.contains("Report Data"));
            }
            _ => panic!("Expected Quote::V4"),
        }
    }

    #[test]
    fn test_quote_v5_body_display() {
        let quote_v5 = create_mock_quote_v5_tdx15();
        let parsed_quote = parse_tdx_quote(&quote_v5).unwrap();
        
        match parsed_quote {
            Quote::V5 { body, .. } => {
                let display_string = format!("{}", body);
                assert!(display_string.contains("Report Body"));
                
                match body {
                    QuoteV5Body::Tdx15(_) => {
                        assert!(display_string.contains("TEE TCB SVN2"));
                        assert!(display_string.contains("MR SERVICETD"));
                    }
                    _ => panic!("Expected Tdx15 body"),
                }
            }
            _ => panic!("Expected Quote::V5"),
        }
    }

    #[test]
    fn test_quote_v5_type_display() {
        let tdx10 = QuoteV5Type::TDX10;
        let display_string = format!("{}", tdx10);
        assert!(display_string.contains("TDX 1.0"));
        
        let tdx15 = QuoteV5Type::TDX15;
        let display_string = format!("{}", tdx15);
        assert!(display_string.contains("TDX 1.5"));
    }

    #[test]
    fn test_quote_parsing_edge_cases() {
        // Test empty quote
        let empty_quote = vec![];
        let result = parse_tdx_quote(&empty_quote);
        assert!(result.is_err());
        
        // Test quote with only header
        let header_only = vec![0u8; QUOTE_HEADER_SIZE];
        let result = parse_tdx_quote(&header_only);
        assert!(result.is_err());
        
        // Test quote v4 with insufficient body
        let mut insufficient_v4 = vec![0u8; QUOTE_HEADER_SIZE + 10];
        insufficient_v4[0] = 4; // Set version
        insufficient_v4[1] = 0;
        let result = parse_tdx_quote(&insufficient_v4);
        assert!(result.is_err());
        
        // Test quote v5 with insufficient header
        let mut insufficient_v5 = vec![0u8; QUOTE_HEADER_SIZE + 2];
        insufficient_v5[0] = 5; // Set version
        insufficient_v5[1] = 0;
        let result = parse_tdx_quote(&insufficient_v5);
        assert!(result.is_err());
    }

    #[test]
    fn test_quote_field_sizes() {
        // Verify that our field sizes match expectations
        assert_eq!(QUOTE_HEADER_SIZE, 48);
        assert_eq!(std::mem::size_of::<QuoteHeader>(), 48);
        assert_eq!(std::mem::size_of::<ReportBody2>(), 584);
        assert_eq!(std::mem::size_of::<ReportBody2v15>(), 648);
        assert_eq!(std::mem::size_of::<QuoteV5Type>(), 2);
    }
}