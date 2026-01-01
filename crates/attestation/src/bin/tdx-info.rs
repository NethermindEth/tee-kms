// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

//! TDX Information Tool
//!
//! Displays TDX attestation information including RTMRs, quote structure,
//! and certificate chain details.

use attestation::certs::{parse_quote_signature, CertChain};
use attestation::quote::{parse_quote, Quote};
use attestation::{Platform, TdxAttestation};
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
    if !Platform::is_available() {
        return Err(format!(
            "TDX not available\n  /dev/tdx_guest: {}\n  /sys/kernel/config/tsm/report: {}",
            if std::path::Path::new("/dev/tdx_guest").exists() {
                "ok"
            } else {
                "missing"
            },
            if std::path::Path::new("/sys/kernel/config/tsm/report").exists() {
                "ok"
            } else {
                "missing"
            }
        )
        .into());
    }

    let attestation = TdxAttestation::generate(&[0u8; 64])?;
    print_attestation(&attestation)?;
    Ok(())
}

fn print_attestation(att: &TdxAttestation) -> Result<(), Box<dyn std::error::Error>> {
    println!("╔══════════════════════════════════════════════════════════════════════════════╗");
    println!("║                          TDX ATTESTATION REPORT                              ║");
    println!("╚══════════════════════════════════════════════════════════════════════════════╝");
    println!();

    // Timestamp
    let ts = att.timestamp;
    let dt = OffsetDateTime::from_unix_timestamp(ts as i64).unwrap_or(OffsetDateTime::UNIX_EPOCH);
    let iso = dt.format(&Rfc3339).unwrap_or_else(|_| "?".to_string());
    println!("timestamp:        {} ({})", ts, iso);

    match parse_quote(&att.quote) {
        Ok(quote) => {
            print_quote(&quote);

            println!();
            println!("── Report Data ──");
            println!("{}", hex::encode(att.report_data));
            println!();
            println!("── RTMR ──");
            println!("RTMR[0]: {}", hex::encode(att.rtmr_state.rtmr0));
            println!("RTMR[1]: {}", hex::encode(att.rtmr_state.rtmr1));
            println!("RTMR[2]: {}", hex::encode(att.rtmr_state.rtmr2));
            println!("RTMR[3]: {}", hex::encode(att.rtmr_state.rtmr3));
            println!();
            println!("── Raw Quote ──");
            let hex_quote = hex::encode(&att.quote);
            println!(
                "{}...{}",
                &hex_quote[..40],
                &hex_quote[hex_quote.len() - 40..]
            );
            println!("quote_size: {} bytes", att.quote.len());

            // Certificates
            println!();
            section("CERTIFICATE CHAIN");
            let sig_offset = quote.signature_data_offset();
            match parse_quote_signature(&att.quote, sig_offset) {
                Ok(sig) => print_signature(&sig),
                Err(e) => println!("Parse error: {}", e),
            }
        }
        Err(e) => {
            println!("Quote parse error: {}", e);
        }
    }

    Ok(())
}

fn section(title: &str) {
    println!("┌{}┐", "─".repeat(78));
    let pad = (76 - title.len()) / 2;
    println!(
        "│{}{}{} │",
        " ".repeat(pad),
        title,
        " ".repeat(76 - pad - title.len())
    );
    println!("└{}┘", "─".repeat(78));
}

fn print_quote(quote: &Quote) {
    let hdr = quote.header();

    println!("version:          {}", quote.version());
    println!("tee_type:         {} (TDX)", hex::encode(hdr.tee_type));
    println!(
        "att_key_type:     {} ({})",
        hex::encode(hdr.att_key_type),
        if hdr.att_key_type == [0x02, 0x00] {
            "ECDSA-P256"
        } else {
            "other"
        }
    );
    println!("vendor_id:        {}", hex::encode(hdr.vendor_id));

    println!();
    println!("── TD Report ──");
    println!("tcb_svn:          {}", hex::encode(quote.tcb_svn()));
    println!("mr_seam:          {}", hex::encode(quote.mr_seam()));
    println!("mr_td:            {}", hex::encode(quote.mr_td()));
    println!("xfam:             {}", hex::encode(quote.xfam()));

    // TD attributes decoding
    let attrs = quote.td_attributes();
    if attrs.len() >= 8 {
        let flags = u64::from_le_bytes([
            attrs[0], attrs[1], attrs[2], attrs[3], attrs[4], attrs[5], attrs[6], attrs[7],
        ]);
        println!(
            "td_attributes:    {} (DEBUG={}, SEPT_VE_DIS={})",
            hex::encode(attrs),
            if flags & 1 != 0 { "1" } else { "0" },
            if flags & (1 << 28) != 0 { "1" } else { "0" }
        );
    } else {
        println!("td_attributes:    {}", hex::encode(attrs));
    }
}

fn print_signature(sig: &attestation::certs::QuoteSignature) {
    println!(
        "signature:        {}... ({} bytes)",
        hex::encode(&sig.signature[..16.min(sig.signature.len())]),
        sig.signature.len()
    );
    println!(
        "attest_key:       {}... ({} bytes)",
        hex::encode(&sig.attest_pub_key[..16.min(sig.attest_pub_key.len())]),
        sig.attest_pub_key.len()
    );

    if let Some(ref dt) = sig.cert_data_type {
        println!("cert_data_type:   {} (type {})", dt, *dt as u16);
        println!("cert_data_size:   {} bytes", sig.cert_data_size);
    }

    if let Some(ref chain) = sig.cert_chain {
        print_cert_chain(chain);
    } else {
        println!("\n(No certificates parsed)");
    }
}

fn print_cert_chain(chain: &CertChain) {
    if chain.certs.is_empty() {
        println!("\n(Certificate chain empty)");
        return;
    }

    println!();
    for (i, cert) in chain.certs.iter().enumerate() {
        let label = match i {
            0 => "PCK (Leaf)",
            _ if i == chain.certs.len() - 1 => "Root CA",
            _ => "Intermediate",
        };
        // Create header content and pad to minimum 40 chars
        let header_content = format!(" {} {} ", i + 1, label);
        let min_width = 40;
        let content_len = header_content.len();
        let total_width = min_width.max(content_len);
        let padding = total_width - content_len;
        let left_pad = padding / 2;
        let right_pad = padding - left_pad;
        
        println!("┌{}{}{}┐", "─".repeat(left_pad), header_content, "─".repeat(right_pad));
        print!("{}", cert);
        println!("└{}┘", "─".repeat(total_width));
        if i < chain.certs.len() - 1 {
            println!();
        }
    }
}
