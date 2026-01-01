// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

//! Certificate chain parsing for TDX quotes.
//!
//! TDX quotes contain an ECDSA signature and a certificate chain that links
//! the attestation key back to Intel's root of trust. This module provides
//! parsing and display utilities for the embedded certificates.
//!
//! ## Quote Signature Structure (DCAP)
//!
//! After the quote body, the signature data is structured as:
//! ```text
//! +----------------------------------+
//! | Signature Data Length (4 bytes)  |
//! +----------------------------------+
//! | ECDSA Signature (64 bytes)       |
//! | - r (32 bytes)                   |
//! | - s (32 bytes)                   |
//! +----------------------------------+
//! | ECDSA Public Key (64 bytes)      |
//! | - x (32 bytes)                   |
//! | - y (32 bytes)                   |
//! +----------------------------------+
//! | Certification Data Type (2 bytes)|
//! +----------------------------------+
//! | Certification Data Size (4 bytes)|
//! +----------------------------------+
//! | Certification Data (variable)    |
//! | - For Type 5: PEM cert chain     |
//! | - For Type 6: QE Report + certs  |
//! +----------------------------------+
//! ```

use crate::error::{Error, Result};
use der::Decode;
use std::fmt;
use x509_cert::Certificate;

/// Certification data types in DCAP quotes
#[repr(u16)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CertDataType {
    /// PPID (Platform Provisioning ID) in plain text
    PpidPlaintext = 1,
    /// PPID encrypted with RSA-2048
    PpidRsa2048 = 2,
    /// PPID encrypted with RSA-3072
    PpidRsa3072 = 3,
    /// PCK leaf certificate only
    PckLeafCert = 4,
    /// Full certificate chain in PEM format
    PckCertChain = 5,
    /// QE Report certification data (contains nested cert chain)
    QeReportCertData = 6,
    /// Platform manifest
    PlatformManifest = 7,
}

impl CertDataType {
    /// Parse from 2-byte little-endian value
    pub fn from_u16(value: u16) -> Option<Self> {
        match value {
            1 => Some(Self::PpidPlaintext),
            2 => Some(Self::PpidRsa2048),
            3 => Some(Self::PpidRsa3072),
            4 => Some(Self::PckLeafCert),
            5 => Some(Self::PckCertChain),
            6 => Some(Self::QeReportCertData),
            7 => Some(Self::PlatformManifest),
            _ => None,
        }
    }
}

impl fmt::Display for CertDataType {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::PpidPlaintext => write!(f, "PPID Plaintext"),
            Self::PpidRsa2048 => write!(f, "PPID RSA-2048"),
            Self::PpidRsa3072 => write!(f, "PPID RSA-3072"),
            Self::PckLeafCert => write!(f, "PCK Leaf Cert"),
            Self::PckCertChain => write!(f, "PCK Cert Chain"),
            Self::QeReportCertData => write!(f, "QE Report + Certs"),
            Self::PlatformManifest => write!(f, "Platform Manifest"),
        }
    }
}

/// Parsed certificate with extracted metadata
#[derive(Debug, Clone)]
pub struct CertInfo {
    /// Certificate subject common name
    pub subject_cn: String,
    /// Certificate issuer common name
    pub issuer_cn: String,
    /// Full subject distinguished name
    pub subject_dn: String,
    /// Full issuer distinguished name
    pub issuer_dn: String,
    /// Serial number (hex)
    pub serial: String,
    /// Not valid before
    pub not_before: String,
    /// Not valid after
    pub not_after: String,
    /// Signature algorithm
    pub sig_alg: String,
    /// Public key algorithm
    pub key_alg: String,
    /// Public key size in bits
    pub key_bits: usize,
    /// Subject Key Identifier (hex), if present
    pub ski: Option<String>,
    /// Authority Key Identifier (hex), if present
    pub aki: Option<String>,
    /// Is CA certificate
    pub is_ca: bool,
    /// SGX/TDX specific extensions
    pub sgx_ext: Vec<SgxExtension>,
    /// Raw DER size
    pub der_size: usize,
}

/// SGX/TDX specific X.509 extension
#[derive(Debug, Clone)]
pub struct SgxExtension {
    /// Extension name
    pub name: String,
    /// Extension value
    pub value: String,
}

/// Parsed certificate chain from a TDX quote
#[derive(Debug, Clone)]
pub struct CertChain {
    /// Certification data type
    pub data_type: CertDataType,
    /// Certificates in chain order (leaf first, root last)
    pub certs: Vec<CertInfo>,
}

/// ECDSA signature data from quote
#[derive(Debug, Clone)]
pub struct QuoteSignature {
    /// ECDSA signature (r || s, 64 bytes for P-256)
    pub signature: Vec<u8>,
    /// Attestation public key (x || y, 64 bytes)
    pub attest_pub_key: Vec<u8>,
    /// Certification data type
    pub cert_data_type: Option<CertDataType>,
    /// Certificate chain (if parseable)
    pub cert_chain: Option<CertChain>,
    /// Raw certification data size
    pub cert_data_size: usize,
}

/// Parse the signature data section of a TDX quote.
pub fn parse_quote_signature(quote_bytes: &[u8], sig_data_offset: usize) -> Result<QuoteSignature> {
    if quote_bytes.len() < sig_data_offset + 4 {
        return Err(Error::QuoteParsing(
            "Quote too short for signature data".to_string(),
        ));
    }

    let mut offset = sig_data_offset;

    // Parse signature data length (4 bytes LE)
    let sig_data_len = u32::from_le_bytes([
        quote_bytes[offset],
        quote_bytes[offset + 1],
        quote_bytes[offset + 2],
        quote_bytes[offset + 3],
    ]) as usize;
    offset += 4;

    if quote_bytes.len() < offset + sig_data_len {
        return Err(Error::QuoteParsing(format!(
            "Quote truncated: signature claims {} bytes, have {}",
            sig_data_len,
            quote_bytes.len() - offset
        )));
    }

    let sig_data = &quote_bytes[offset..offset + sig_data_len];
    let mut pos = 0;

    // ECDSA signature (64 bytes: r[32] || s[32])
    if sig_data.len() < 64 {
        return Err(Error::QuoteParsing("Signature data too short".to_string()));
    }
    let signature = sig_data[pos..pos + 64].to_vec();
    pos += 64;

    // Attestation public key (64 bytes: x[32] || y[32])
    if sig_data.len() < pos + 64 {
        return Err(Error::QuoteParsing("Missing attestation key".to_string()));
    }
    let attest_pub_key = sig_data[pos..pos + 64].to_vec();
    pos += 64;

    // Certification data type (2 bytes LE)
    if sig_data.len() < pos + 2 {
        return Err(Error::QuoteParsing("Missing cert data type".to_string()));
    }
    let cert_type_raw = u16::from_le_bytes([sig_data[pos], sig_data[pos + 1]]);
    let cert_data_type = CertDataType::from_u16(cert_type_raw);
    pos += 2;

    // Certification data size (4 bytes LE)
    if sig_data.len() < pos + 4 {
        return Err(Error::QuoteParsing("Missing cert data size".to_string()));
    }
    let cert_data_size = u32::from_le_bytes([
        sig_data[pos],
        sig_data[pos + 1],
        sig_data[pos + 2],
        sig_data[pos + 3],
    ]) as usize;
    pos += 4;

    // Parse certification data
    let cert_chain = if let Some(data_type) = cert_data_type {
        if sig_data.len() >= pos + cert_data_size {
            let cert_data = &sig_data[pos..pos + cert_data_size];
            parse_cert_data(data_type, cert_data).ok()
        } else {
            None
        }
    } else {
        None
    };

    Ok(QuoteSignature {
        signature,
        attest_pub_key,
        cert_data_type,
        cert_chain,
        cert_data_size,
    })
}

/// Parse certification data based on type
fn parse_cert_data(data_type: CertDataType, data: &[u8]) -> Result<CertChain> {
    match data_type {
        CertDataType::PckCertChain | CertDataType::PckLeafCert => parse_pem_chain(data_type, data),
        CertDataType::QeReportCertData => {
            // Type 6: QE Report (384 bytes) + QE Report Signature (64 bytes) +
            //         QE Auth Data Len (2) + QE Auth Data + Cert Type (2) + Cert Size (4) + Certs
            parse_qe_report_cert_data(data)
        }
        _ => Ok(CertChain {
            data_type,
            certs: Vec::new(),
        }),
    }
}

/// Parse QE Report certification data (Type 6)
fn parse_qe_report_cert_data(data: &[u8]) -> Result<CertChain> {
    // QE Report structure:
    // - QE Report (384 bytes)
    // - QE Report Signature (64 bytes)
    // - QE Auth Data Size (2 bytes)
    // - QE Auth Data (variable)
    // - QE Cert Data Type (2 bytes)
    // - QE Cert Data Size (4 bytes)
    // - QE Cert Data (PEM certs)

    let min_size = 384 + 64 + 2;
    if data.len() < min_size {
        return Err(Error::QuoteParsing("QE Report data too short".to_string()));
    }

    let mut pos = 384 + 64; // Skip QE Report and signature

    // QE Auth Data Size
    let auth_size = u16::from_le_bytes([data[pos], data[pos + 1]]) as usize;
    pos += 2;

    // Skip QE Auth Data
    if data.len() < pos + auth_size {
        return Err(Error::QuoteParsing("QE Auth data truncated".to_string()));
    }
    pos += auth_size;

    // Nested cert data type
    if data.len() < pos + 2 {
        return Err(Error::QuoteParsing("Missing nested cert type".to_string()));
    }
    let nested_type_raw = u16::from_le_bytes([data[pos], data[pos + 1]]);
    let nested_type = CertDataType::from_u16(nested_type_raw).unwrap_or(CertDataType::PckCertChain);
    pos += 2;

    // Nested cert data size
    if data.len() < pos + 4 {
        return Err(Error::QuoteParsing("Missing nested cert size".to_string()));
    }
    let nested_size =
        u32::from_le_bytes([data[pos], data[pos + 1], data[pos + 2], data[pos + 3]]) as usize;
    pos += 4;

    // Parse nested cert data
    if data.len() < pos + nested_size {
        return Err(Error::QuoteParsing(
            "Nested cert data truncated".to_string(),
        ));
    }

    parse_pem_chain(nested_type, &data[pos..pos + nested_size])
}

/// Parse PEM-encoded certificate chain
fn parse_pem_chain(data_type: CertDataType, pem_data: &[u8]) -> Result<CertChain> {
    let pem_str = std::str::from_utf8(pem_data)
        .map_err(|_| Error::QuoteParsing("Cert data not valid UTF-8".to_string()))?;

    let mut certs = Vec::new();

    for pem_block in pem_str.split("-----END CERTIFICATE-----") {
        let trimmed = pem_block.trim();
        if trimmed.is_empty() || !trimmed.contains("-----BEGIN CERTIFICATE-----") {
            continue;
        }

        let full_pem = format!("{}-----END CERTIFICATE-----", trimmed);

        if let Some(der_bytes) = pem_to_der(&full_pem) {
            if let Ok(cert_info) = parse_x509_der(&der_bytes) {
                certs.push(cert_info);
            }
        }
    }

    Ok(CertChain { data_type, certs })
}

/// Convert PEM to DER format
fn pem_to_der(pem: &str) -> Option<Vec<u8>> {
    let begin = "-----BEGIN CERTIFICATE-----";
    let end = "-----END CERTIFICATE-----";

    let start = pem.find(begin)? + begin.len();
    let end_pos = pem.find(end)?;

    let base64_content: String = pem[start..end_pos]
        .chars()
        .filter(|c| !c.is_whitespace())
        .collect();

    base64::Engine::decode(&base64::engine::general_purpose::STANDARD, &base64_content).ok()
}

/// Parse a DER-encoded X.509 certificate
fn parse_x509_der(der_bytes: &[u8]) -> Result<CertInfo> {
    let cert = Certificate::from_der(der_bytes)
        .map_err(|e| Error::QuoteParsing(format!("X.509 parse error: {}", e)))?;

    let tbs = &cert.tbs_certificate;

    let subject_cn = extract_cn(&tbs.subject);
    let subject_dn = format_dn(&tbs.subject);
    let issuer_cn = extract_cn(&tbs.issuer);
    let issuer_dn = format_dn(&tbs.issuer);
    let serial = hex::encode(tbs.serial_number.as_bytes());
    let not_before = format_time(&tbs.validity.not_before);
    let not_after = format_time(&tbs.validity.not_after);
    let sig_alg = format_alg(&cert.signature_algorithm);
    let (key_alg, key_bits) = extract_key_info(&tbs.subject_public_key_info);

    let mut ski = None;
    let mut aki = None;
    let mut is_ca = false;
    let mut sgx_ext = Vec::new();

    if let Some(extensions) = &tbs.extensions {
        for ext in extensions.iter() {
            let oid = ext.extn_id.to_string();
            match oid.as_str() {
                "2.5.29.14" => ski = Some(hex::encode(ext.extn_value.as_bytes())),
                "2.5.29.35" => aki = Some(hex::encode(ext.extn_value.as_bytes())),
                "2.5.29.19" => {
                    let bytes = ext.extn_value.as_bytes();
                    if bytes.len() >= 4 && bytes[2] == 0x01 && bytes[3] == 0xFF {
                        is_ca = true;
                    }
                }
                _ if oid.starts_with("1.2.840.113741.1.13") => {
                    if let Some(sgx) = parse_sgx_ext(&oid, ext.extn_value.as_bytes()) {
                        sgx_ext.push(sgx);
                    }
                }
                _ => {}
            }
        }
    }

    Ok(CertInfo {
        subject_cn,
        issuer_cn,
        subject_dn,
        issuer_dn,
        serial,
        not_before,
        not_after,
        sig_alg,
        key_alg,
        key_bits,
        ski,
        aki,
        is_ca,
        sgx_ext,
        der_size: der_bytes.len(),
    })
}

/// Extract Common Name from distinguished name
fn extract_cn(name: &x509_cert::name::Name) -> String {
    for rdn in name.0.iter() {
        for attr in rdn.0.iter() {
            if attr.oid.to_string() == "2.5.4.3" {
                return decode_attr_value(&attr.value);
            }
        }
    }
    "Unknown".to_string()
}

/// Decode X.500 attribute value
fn decode_attr_value(value: &der::asn1::Any) -> String {
    if let Ok(s) = value.decode_as::<der::asn1::Utf8StringRef>() {
        return s.as_str().to_string();
    }
    if let Ok(s) = value.decode_as::<der::asn1::PrintableStringRef>() {
        return s.as_str().to_string();
    }
    if let Ok(s) = value.decode_as::<der::asn1::Ia5StringRef>() {
        return s.as_str().to_string();
    }
    hex::encode(value.value())
}

/// Format distinguished name
fn format_dn(name: &x509_cert::name::Name) -> String {
    let mut parts = Vec::new();
    for rdn in name.0.iter() {
        for attr in rdn.0.iter() {
            let oid = attr.oid.to_string();
            let oid_name = match oid.as_str() {
                "2.5.4.3" => "CN",
                "2.5.4.6" => "C",
                "2.5.4.7" => "L",
                "2.5.4.8" => "ST",
                "2.5.4.10" => "O",
                "2.5.4.11" => "OU",
                _ => continue,
            };
            parts.push(format!("{}={}", oid_name, decode_attr_value(&attr.value)));
        }
    }
    parts.join(", ")
}

/// Format time value
fn format_time(time: &x509_cert::time::Time) -> String {
    match time {
        x509_cert::time::Time::UtcTime(t) => t.to_date_time().to_string(),
        x509_cert::time::Time::GeneralTime(t) => t.to_date_time().to_string(),
    }
}

/// Format algorithm identifier
fn format_alg(alg: &x509_cert::spki::AlgorithmIdentifierOwned) -> String {
    match alg.oid.to_string().as_str() {
        "1.2.840.10045.4.3.2" => "ECDSA-SHA256".to_string(),
        "1.2.840.10045.4.3.3" => "ECDSA-SHA384".to_string(),
        "1.2.840.10045.4.3.4" => "ECDSA-SHA512".to_string(),
        "1.2.840.113549.1.1.11" => "RSA-SHA256".to_string(),
        oid => oid.to_string(),
    }
}

/// Extract public key info
fn extract_key_info(spki: &x509_cert::spki::SubjectPublicKeyInfoOwned) -> (String, usize) {
    let oid_str = spki.algorithm.oid.to_string();
    let alg = match oid_str.as_str() {
        "1.2.840.10045.2.1" => "ECDSA",
        "1.2.840.113549.1.1.1" => "RSA",
        _ => &oid_str,
    };
    let bits = spki.subject_public_key.raw_bytes().len() * 8;
    (alg.to_string(), bits)
}

/// Parse SGX extension
fn parse_sgx_ext(oid: &str, value: &[u8]) -> Option<SgxExtension> {
    let name = match oid {
        "1.2.840.113741.1.13.1" => "SGX Extensions",
        "1.2.840.113741.1.13.1.2" => "TCB",
        "1.2.840.113741.1.13.1.2.17" => "PCESVN",
        "1.2.840.113741.1.13.1.2.18" => "CPUSVN",
        "1.2.840.113741.1.13.1.3" => "PCE-ID",
        "1.2.840.113741.1.13.1.4" => "FMSPC",
        "1.2.840.113741.1.13.1.5" => "SGX Type",
        "1.2.840.113741.1.13.1.6" => "Platform Instance ID",
        _ if oid.starts_with("1.2.840.113741.1.13.1.2.") => return None, // Skip individual TCB components
        _ => return None,
    };

    // Decode value
    let decoded = if oid == "1.2.840.113741.1.13.1.4" && value.len() >= 8 {
        // FMSPC is OCTET STRING containing 6 bytes
        hex::encode(&value[2..8.min(value.len())])
    } else if value.len() > 20 {
        format!("{}...", hex::encode(&value[..20]))
    } else {
        hex::encode(value)
    };

    Some(SgxExtension {
        name: name.to_string(),
        value: decoded,
    })
}

impl fmt::Display for CertInfo {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        writeln!(f, "Subject:  {}", self.subject_dn)?;
        writeln!(f, "Issuer:   {}", self.issuer_dn)?;
        writeln!(f, "Serial:   {}", &self.serial[..self.serial.len().min(40)])?;
        writeln!(f, "Valid:    {} to {}", self.not_before, self.not_after)?;
        writeln!(
            f,
            "Key:      {} {} bits, {}",
            self.key_alg, self.key_bits, self.sig_alg
        )?;
        if !self.sgx_ext.is_empty() {
            for ext in &self.sgx_ext {
                writeln!(f, "{}:  {}", ext.name, ext.value)?;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_cert_data_type_parsing() {
        assert_eq!(CertDataType::from_u16(5), Some(CertDataType::PckCertChain));
        assert_eq!(
            CertDataType::from_u16(6),
            Some(CertDataType::QeReportCertData)
        );
        assert_eq!(CertDataType::from_u16(99), None);
    }

    #[test]
    fn test_pem_to_der() {
        let test_pem = "-----BEGIN CERTIFICATE-----\nTUlJ\n-----END CERTIFICATE-----";
        let result = pem_to_der(test_pem);
        assert!(result.is_some());
    }
}
