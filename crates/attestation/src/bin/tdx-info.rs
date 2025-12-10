// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

//! TDX Information Tool
//!
//! Simple tool to print TDX RTMR values, quote, and certificate chain.
//! Output is designed to be grep-friendly.

use attestation::{TdxAttester, x509};
use std::process;
use time::format_description::well_known::Rfc3339;
use time::OffsetDateTime;

fn main() {
    if let Err(e) = run() {
        eprintln!("Error: {}", e);
        process::exit(1);
    }
}

fn run() -> Result<(), Box<dyn std::error::Error>> {
    // Check TDX availability
    if !TdxAttester::is_tdx_available() {
        return Err(format!(
            "TDX is not available on this system\n  - /dev/tdx_guest: {}\n  - /sys/kernel/config/tsm/report: {}",
            if std::path::Path::new("/dev/tdx_guest").exists() { "exists" } else { "missing" },
            if std::path::Path::new("/sys/kernel/config/tsm/report").exists() { "exists" } else { "missing" }
        ).into());
    }

    // Create attester and generate attestation
    let attester = TdxAttester::new()?;
    let report_data = [0u8; 64];
    let attestation = attester.attest(&report_data)?;

    // Print attestation information
    print_attestation(&attestation)?;

    Ok(())
}

fn print_attestation(attestation: &attestation::TdxAttestation) -> Result<(), Box<dyn std::error::Error>> {
    println!("=== TDX Attestation Report ===");
    println!();

    // Print timestamp
    print_timestamp(attestation.timestamp);
    println!();

    // Print RTMR values
    print_rtmr_state(&attestation.rtmr_state);
    println!();

    // Print report data
    println!("report_data: {}", hex::encode(attestation.report_data));
    println!();

    // Print quote preview
    print_quote_preview(&attestation.quote);
    println!();

    // Parse and display certificates
    print_certificates(&attestation.quote)?;

    Ok(())
}

fn print_timestamp(timestamp: u64) {
    let datetime = OffsetDateTime::from_unix_timestamp(timestamp as i64)
        .unwrap_or(OffsetDateTime::UNIX_EPOCH);
    
    let formatted = datetime.format(&Rfc3339)
        .unwrap_or_else(|_| format!("{}", timestamp));
    
    println!("timestamp: {} ({})", timestamp, formatted);
}

fn print_rtmr_state(state: &attestation::RtmrState) {
    println!("rtmr0: {}", hex::encode(state.rtmr0));
    println!("rtmr1: {}", hex::encode(state.rtmr1));
    println!("rtmr2: {}", hex::encode(state.rtmr2));
    println!("rtmr3: {}", hex::encode(state.rtmr3));
}

fn print_quote_preview(quote: &[u8]) {
    let quote_hex = hex::encode(quote);
    let preview = if quote_hex.len() > 60 {
        format!(
            "0x{}...{} ({} bytes)",
            &quote_hex[..20],
            &quote_hex[quote_hex.len() - 40..],
            quote.len()
        )
    } else {
        format!("0x{} ({} bytes)", quote_hex, quote.len())
    };
    println!("quote: {}", preview);
}

fn print_certificates(quote: &[u8]) -> Result<(), Box<dyn std::error::Error>> {
    let cert_data = match x509::find_cert_data(quote) {
        Some(data) => data,
        None => return Ok(()), // No certificates found, not an error
    };

    let certs = x509::extract_pem_certificates(cert_data);

    for (i, pem) in certs.iter().enumerate() {
        println!("=== Certificate {} ===", i);

        if let Some(info) = x509::parse_cert_info(pem) {
            println!("subject: {}", info.subject);
            println!("issuer: {}", info.issuer);
            println!("serial: {}", info.serial);
            println!("not_before: {}", info.not_before);
            println!("not_after: {}", info.not_after);
            println!();

            // Print PEM body
            for line in x509::pem_body_lines(pem) {
                println!("\t{}", line);
            }
            println!();
        }
    }

    Ok(())
}
