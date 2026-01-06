//! Certificate Authority for TEE-KMS
//!
//! This crate provides certificate management for external namespaces (non-guardian).
//! It handles:
//! - Certificate issuance for TEE nodes in external namespaces
//! - Certificate revocation and tracking
//! - Namespace-specific identity management
//! - TDX quote certificate chain parsing and display
//!
//! ## Design Notes
//!
//! The "guardian" namespace is reserved for the Guardian cluster itself and uses
//! direct attestation-based trust (no certificates). All other namespaces use
//! certificates for identity, allowing TEE applications to verify each other
//! with standard TLS/mTLS without re-implementing attestation verification.
//!
//! ## Namespace Model
//!
//! Each namespace represents a tenant (e.g., "company-k8s-prod") with:
//! - Its own measurement whitelist in the external measurement registry
//! - A derived signing key (from the Guardian cluster's root key)
//! - Certificates bound to node measurement_id (hardware + software identity)
//!
//! ## Identity Model
//!
//! For external namespaces, node identity is tied to hardware + software:
//! - If software changes (different RTMR values) -> new measurement_id -> new cert needed
//! - If hardware changes (different CPU) -> new platform_id -> new cert needed
//! - IP address changes do NOT affect identity
//!
//! ## Future Implementation
//!
//! This crate is currently a stub. Full implementation will include:
//! - X.509 certificate generation with TDX-bound fields
//! - RAFT-replicated serial number assignment
//! - CRL (Certificate Revocation List) generation
//! - OCSP responder for real-time revocation checks

mod error;
mod quote_certs;
mod quote_certs_parse;
mod types;

pub use error::{CertificateError, CertificateResult};
pub use quote_certs::{
    CertChain, CertDataType, CertInfo, QuoteSignature, QuoteSignatureError, SgxExtension,
};
pub use quote_certs_parse::parse_quote_signature;
pub use types::{
    Certificate, CertificateRequest, CertificateStatus, IssuedCertificate, Namespace,
    NamespaceConfig, RevocationReason,
};

/// Reserved namespace name for the Guardian cluster itself
/// Guardian nodes use direct attestation, not certificates
pub const GUARDIAN_NAMESPACE: &str = "guardian";

/// Check if a namespace name is reserved
#[must_use]
pub fn is_reserved_namespace(name: &str) -> bool {
    name == GUARDIAN_NAMESPACE
}
