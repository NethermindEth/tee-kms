// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

//! X.509 Certificate Utilities
//!
//! Simple helpers for extracting and displaying certificates from TDX quotes.

use base64::Engine;
use der::Decode;
use x509_cert::Certificate;

/// Parsed certificate information for display
#[derive(Debug, Clone)]
pub struct CertificateInfo {
    pub subject: String,
    pub issuer: String,
    pub serial: String,
    pub not_before: String,
    pub not_after: String,
    pub pem: String,
}

/// Find certificate data in TDX quote by searching for PEM markers
pub fn find_cert_data(quote: &[u8]) -> Option<&[u8]> {
    let begin = b"-----BEGIN CERTIFICATE-----";
    let end = b"-----END CERTIFICATE-----";
    
    let start = quote.windows(begin.len()).position(|w| w == begin)?;
    let end_pos = quote[start..].windows(end.len()).rposition(|w| w == end)?;
    
    Some(&quote[start..start + end_pos + end.len()])
}

/// Extract individual PEM certificates from certificate chain data
pub fn extract_pem_certificates(cert_data: &[u8]) -> Vec<String> {
    String::from_utf8_lossy(cert_data)
        .split("-----BEGIN CERTIFICATE-----")
        .skip(1)
        .filter_map(|cert| {
            let end_idx = cert.find("-----END CERTIFICATE-----")?;
            Some(format!("-----BEGIN CERTIFICATE-----{}-----END CERTIFICATE-----", &cert[..end_idx + 25]))
        })
        .collect()
}

/// Parse certificate information from PEM
pub fn parse_cert_info(pem: &str) -> Option<CertificateInfo> {
    let der = pem_to_der(pem)?;
    let cert = Certificate::from_der(&der).ok()?;
    let tbs = &cert.tbs_certificate;

    Some(CertificateInfo {
        subject: rdn_to_string(&tbs.subject),
        issuer: rdn_to_string(&tbs.issuer),
        serial: hex::encode(tbs.serial_number.as_bytes()),
        not_before: format_x509_time(&tbs.validity.not_before),
        not_after: format_x509_time(&tbs.validity.not_after),
        pem: pem.to_string(),
    })
}

/// Extract base64 content from PEM (without BEGIN/END markers)
pub fn pem_body_lines(pem: &str) -> Vec<String> {
    pem.lines()
        .map(str::trim)
        .filter(|line| !line.contains("CERTIFICATE") && !line.is_empty())
        .map(String::from)
        .collect()
}

/// Convert PEM to DER format
fn pem_to_der(pem: &str) -> Option<Vec<u8>> {
    let lines: Vec<&str> = pem.trim().lines().collect();
    let start = lines.iter().position(|l| l.contains("BEGIN"))?;
    let end = lines.iter().position(|l| l.contains("END"))?;
    
    if start >= end { return None; }
    
    let base64: String = lines[start + 1..end].iter().map(|l| l.trim()).collect();
    base64::engine::general_purpose::STANDARD.decode(&base64).ok()
}

/// Format X.509 Time using the time crate
fn format_x509_time(x509_time: &x509_cert::time::Time) -> String {
    use time::{OffsetDateTime, Month};
    use x509_cert::time::Time;

    // Extract datetime components from X.509 Time
    let (year, month, day, hour, minute, second) = match x509_time {
        Time::UtcTime(utc) => {
            let dt = utc.to_date_time();
            (dt.year(), dt.month(), dt.day(), dt.hour(), dt.minutes(), dt.seconds())
        }
        Time::GeneralTime(gen) => {
            let dt = gen.to_date_time();
            (dt.year(), dt.month(), dt.day(), dt.hour(), dt.minutes(), dt.seconds())
        }
    };

    // Convert to time crate's types and format
    let result = Month::try_from(month)
        .ok()
        .and_then(|m| {
            OffsetDateTime::from_unix_timestamp(0)
                .ok()?
                .replace_year(year.into()).ok()?
                .replace_month(m).ok()?
                .replace_day(day).ok()?
                .replace_hour(hour).ok()?
                .replace_minute(minute).ok()?
                .replace_second(second).ok()
        })
        .and_then(|dt| {
            use time::format_description::well_known::Rfc3339;
            dt.format(&Rfc3339).ok()
        });

    result.unwrap_or_else(|| {
        format!("{:04}-{:02}-{:02} {:02}:{:02}:{:02} UTC", year, month, day, hour, minute, second)
    })
}

/// Convert RDN (Relative Distinguished Name) to string
fn rdn_to_string(rdn: &x509_cert::name::RdnSequence) -> String {
    rdn.0.iter()
        .flat_map(|rdn| rdn.0.iter())
        .map(|attr| {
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
                _ => return format!("{}={}", oid, value),
            };
            
            format!("{}={}", key, value)
        })
        .collect::<Vec<_>>()
        .join(", ")
}
