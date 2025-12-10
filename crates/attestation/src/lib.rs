// Copyright (c) 2024 Nethermind
//
// SPDX-License-Identifier: Apache-2.0

//! TDX Attestation Library
//! 
//! This crate provides a simple interface for TDX attestation based on the
//! confidential containers guest-components implementation.

pub use types::*;
pub use error::AttestationError;
pub use attester::TdxAttester;

pub mod types;
pub mod error;
pub mod attester;
pub mod x509;
mod report;
mod rtmr;
mod tsm_report;

