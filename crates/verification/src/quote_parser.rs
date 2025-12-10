use anyhow::{anyhow, Result};
use base64::Engine;
use der::Decode;
use serde::{Deserialize, Serialize};
use std::convert::TryInto;
use tracing::{debug, warn};
use x509_cert::Certificate;
use x509_cert::Certificate;
use der::Decode;
use x509_cert::Certificate;
use der::Decode;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ParsedTdxQuote {
    pub version: u16,
    pub att_key_type: u16,
    pub tee_type: u32,
    pub qe_svn: u16,
    pub pce_svn: u16,
    pub qe_vendor_id: [u8; 16],
    pub user_data: [u8; 20],
    
    // TD Info fields
    pub mr_td: [u8; 48],
    pub mr_config_id: [u8; 48],
    pub mr_owner: [u8; 48],
    pub mr_owner_config: [u8; 48],
    pub rtmr_0: [u8; 48],
    pub rtmr_1: [u8; 48],
    pub rtmr_2: [u8; 48],
    pub rtmr_3: [u8; 48],
    pub report_data: [u8; 64],
    
    // Additional fields
    pub attributes: [u8; 8],
    pub xfam: [u8; 8],
    pub servtd_hash: [u8; 48],
}

pub struct TdxQuoteParser;

impl TdxQuoteParser {
    pub fn new() -> Self {
        Self
    }

    pub fn parse_quote(&self, quote_bytes: &[u8]) -> Result<ParsedTdxQuote> {
        debug!("Parsing TDX quote of {} bytes", quote_bytes.len());

        if quote_bytes.len() < 584 {
            return Err(anyhow!("Quote too short: {} bytes", quote_bytes.len()));
        }

        let mut offset = 0;

        // Parse quote header
        let version = u16::from_le_bytes(
            quote_bytes[offset..offset + 2]
                .try_into()
                .map_err(|_| anyhow!("Failed to parse version"))?,
        );
        offset += 2;

        let att_key_type = u16::from_le_bytes(
            quote_bytes[offset..offset + 2]
                .try_into()
                .map_err(|_| anyhow!("Failed to parse att_key_type"))?,
        );
        offset += 2;

        let tee_type = u32::from_le_bytes(
            quote_bytes[offset..offset + 4]
                .try_into()
                .map_err(|_| anyhow!("Failed to parse tee_type"))?,
        );
        offset += 4;

        // Skip reserved fields
        offset += 2; // reserved

        let qe_svn = u16::from_le_bytes(
            quote_bytes[offset..offset + 2]
                .try_into()
                .map_err(|_| anyhow!("Failed to parse qe_svn"))?,
        );
        offset += 2;

        let pce_svn = u16::from_le_bytes(
            quote_bytes[offset..offset + 2]
                .try_into()
                .map_err(|_| anyhow!("Failed to parse pce_svn"))?,
        );
        offset += 2;

        let qe_vendor_id: [u8; 16] = quote_bytes[offset..offset + 16]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse qe_vendor_id"))?;
        offset += 16;

        let user_data: [u8; 20] = quote_bytes[offset..offset + 20]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse user_data"))?;
        offset += 20;

        // Validate quote version and type
        if version != 4 {
            warn!("Unexpected quote version: {}", version);
        }

        if tee_type != 0x00000081 {
            // 0x81 is TDX TEE type
            return Err(anyhow!("Invalid TEE type for TDX: {:#x}", tee_type));
        }

        // Parse TD Report (starts at offset 48)
        offset = 48;

        // Parse TD Info structure
        let mr_td: [u8; 48] = quote_bytes[offset..offset + 48]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse mr_td"))?;
        offset += 48;

        let mr_config_id: [u8; 48] = quote_bytes[offset..offset + 48]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse mr_config_id"))?;
        offset += 48;

        let mr_owner: [u8; 48] = quote_bytes[offset..offset + 48]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse mr_owner"))?;
        offset += 48;

        let mr_owner_config: [u8; 48] = quote_bytes[offset..offset + 48]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse mr_owner_config"))?;
        offset += 48;

        let rtmr_0: [u8; 48] = quote_bytes[offset..offset + 48]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse rtmr_0"))?;
        offset += 48;

        let rtmr_1: [u8; 48] = quote_bytes[offset..offset + 48]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse rtmr_1"))?;
        offset += 48;

        let rtmr_2: [u8; 48] = quote_bytes[offset..offset + 48]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse rtmr_2"))?;
        offset += 48;

        let rtmr_3: [u8; 48] = quote_bytes[offset..offset + 48]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse rtmr_3"))?;
        offset += 48;

        let servtd_hash: [u8; 48] = quote_bytes[offset..offset + 48]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse servtd_hash"))?;
        offset += 48;

        let attributes: [u8; 8] = quote_bytes[offset..offset + 8]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse attributes"))?;
        offset += 8;

        let xfam: [u8; 8] = quote_bytes[offset..offset + 8]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse xfam"))?;
        offset += 8;

        // Skip to report data (at offset 432 in TD Report)
        offset = 48 + 432;
        let report_data: [u8; 64] = quote_bytes[offset..offset + 64]
            .try_into()
            .map_err(|_| anyhow!("Failed to parse report_data"))?;

        debug!("Successfully parsed TDX quote");
        debug!("  Version: {}", version);
        debug!("  TEE Type: {:#x}", tee_type);
        debug!("  QE SVN: {}", qe_svn);
        debug!("  PCE SVN: {}", pce_svn);
        debug!("  MR_TD: {}", hex::encode(&mr_td));
        debug!("  MR_CONFIG_ID: {}", hex::encode(&mr_config_id));

        Ok(ParsedTdxQuote {
            version,
            att_key_type,
            tee_type,
            qe_svn,
            pce_svn,
            qe_vendor_id,
            user_data,
            mr_td,
            mr_config_id,
            mr_owner,
            mr_owner_config,
            rtmr_0,
            rtmr_1,
            rtmr_2,
            rtmr_3,
            report_data,
            attributes,
            xfam,
            servtd_hash,
        })
    }

    pub fn validate_quote_structure(&self, quote_bytes: &[u8]) -> Result<()> {
        if quote_bytes.len() < 584 {
            return Err(anyhow!("Quote too short for TDX format"));
        }

        // Check magic bytes or signature patterns if applicable
        let version = u16::from_le_bytes([quote_bytes[0], quote_bytes[1]]);
        if version != 4 {
            warn!("Unexpected quote version: {}", version);
        }

        let tee_type = u32::from_le_bytes([
            quote_bytes[4],
            quote_bytes[5],
            quote_bytes[6],
            quote_bytes[7],
        ]);
        if tee_type != 0x00000081 {
            return Err(anyhow!("Invalid TEE type for TDX: {:#x}", tee_type));
        }

        debug!("Quote structure validation passed");
        Ok(())
    }
}

impl Default for TdxQuoteParser {
    fn default() -> Self {
        Self::new()
    }
}

/// Parsed certificate information
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CertificateInfo {
    pub subject: String,
    pub issuer: String,
    pub serial: String,
    pub not_before: String,
    pub not_after: String,
    pub pem: String,
}

impl TdxQuoteParser {
    /// Find and extract certificate data from quote
    pub fn extract_certificates(&self, quote_bytes: &[u8]) -> Result<Vec<CertificateInfo>> {
        let cert_data = self.find_cert_data(quote_bytes)
            .ok_or_else(|| anyhow!("No certificate data found in quote"))?;

        let cert_string = String::from_utf8_lossy(cert_data);
        let certs: Vec<CertificateInfo> = cert_string
            .split("-----BEGIN CERTIFICATE-----")
            .skip(1)
            .filter_map(|cert| {
                cert.find("-----END CERTIFICATE-----").and_then(|end_idx| {
                    let pem = format!(
                        "-----BEGIN CERTIFICATE-----{}-----END CERTIFICATE-----",
                        &cert[..end_idx + 25]
                    );
                    Self::parse_cert_info(&pem)
                })
            })
            .collect();

        if certs.is_empty() {
            return Err(anyhow!("Failed to parse any certificates"));
        }

        Ok(certs)
    }

    /// Find certificate data in TDX quote
    fn find_cert_data<'a>(&self, quote: &'a [u8]) -> Option<&'a [u8]> {
        let search = b"-----BEGIN CERTIFICATE-----";
        let pos = quote
            .windows(search.len())
            .position(|window| window == search)?;

        let end_marker = b"-----END CERTIFICATE-----";
        let end_pos = quote[pos..]
            .windows(end_marker.len())
            .rposition(|window| window == end_marker)?;

        Some(&quote[pos..pos + end_pos + end_marker.len()])
    }

    /// Parse certificate information from PEM
    fn parse_cert_info(pem: &str) -> Option<CertificateInfo> {
        let der_data = Self::pem_to_der(pem)?;
        let cert = Certificate::from_der(&der_data).ok()?;

        Some(CertificateInfo {
            subject: Self::rdn_to_string(&cert.tbs_certificate.subject),
            issuer: Self::rdn_to_string(&cert.tbs_certificate.issuer),
            serial: hex::encode(cert.tbs_certificate.serial_number.as_bytes()),
            not_before: Self::format_time(&cert.tbs_certificate.validity.not_before),
            not_after: Self::format_time(&cert.tbs_certificate.validity.not_after),
            pem: pem.to_string(),
        })
    }

    /// Convert PEM to DER format
    fn pem_to_der(pem: &str) -> Option<Vec<u8>> {
        let pem = pem.trim();
        let lines: Vec<&str> = pem.lines().collect();

        let start = lines.iter().position(|l| l.contains("BEGIN CERTIFICATE"))?;
        let end = lines.iter().position(|l| l.contains("END CERTIFICATE"))?;

        if start >= end {
            return None;
        }

        let base64_content: String = lines[start + 1..end].iter().map(|l| l.trim()).collect();

        base64::engine::general_purpose::STANDARD
            .decode(&base64_content)
            .ok()
    }

    /// Format X.509 Time to human-readable format
    fn format_time(time: &x509_cert::time::Time) -> String {
        use x509_cert::time::Time;

        let time_str = format!("{:?}", time);
        
        if let (Some(year), Some(month), Some(day), Some(hour), Some(min), Some(sec)) = (
            Self::extract_field(&time_str, "year: "),
            Self::extract_field(&time_str, "month: "),
            Self::extract_field(&time_str, "day: "),
            Self::extract_field(&time_str, "hour: "),
            Self::extract_field(&time_str, "minutes: "),
            Self::extract_field(&time_str, "seconds: "),
        ) {
            format!(
                "{:04}-{:02}-{:02} {:02}:{:02}:{:02} UTC",
                year, month, day, hour, min, sec
            )
        } else {
            time_str
        }
    }

    /// Extract numeric field from debug string
    fn extract_field(s: &str, field: &str) -> Option<u32> {
        let start = s.find(field)? + field.len();
        let rest = &s[start..];
        let end = rest
            .find(|c: char| !c.is_ascii_digit())
            .unwrap_or(rest.len());
        rest[..end].parse().ok()
    }

    /// Convert RDN to string
    fn rdn_to_string(rdn: &x509_cert::name::RdnSequence) -> String {
        let mut parts = Vec::new();

        for relative_dn in rdn.0.iter() {
            for attr in relative_dn.0.iter() {
                let oid = attr.oid.to_string();
                let value = String::from_utf8(attr.value.value().to_vec())
                    .unwrap_or_else(|_| hex::encode(attr.value.value()));

                let key = match oid.as_str() {
                    "2.5.4.3" => "CN",
                    "2.5.4.10" => "O",
                    "2.5.4.11" => "OU",
                    "2.5.4.6" => "C",
                    "2.5.4.7" => "L",
                    "2.5.4.8" => "ST",
                    _ => &oid,
                };

                parts.push(format!("{}={}", key, value));
            }
        }

        parts.join(", ")
    }
}