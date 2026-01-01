//! Node identity keypair for gossip protocol authentication.
//!
//! # Security Model
//!
//! Each guardian node has a secp256k1 keypair used to sign peer gossip advertisements.
//! This provides **identity continuity** across restarts - peers recognize returning nodes
//! by their public key even if IP addresses change.
//!
//! ## Trust Hierarchy
//!
//! ```text
//! TDX Hardware Root of Trust
//!         │
//!         ▼
//! TDX Attestation (RTMRs prove code integrity)
//!         │
//!         ▼
//! TrustedPeerRegistry (attested peers only)
//!         │
//!         ▼
//! NodeKeypair (identity within trusted set)
//! ```
//!
//! The keypair does NOT establish trust - TDX attestation does that. The keypair
//! only provides identity persistence for already-trusted peers.
//!
//! ## Key Storage
//!
//! - Raw 32-byte secp256k1 secret key stored at configured path
//! - File permissions set to 0600 (owner read/write only) on Unix
//! - Parent directories created with default permissions if needed
//! - Generated via `rand::thread_rng()` (OS entropy source)
//!
//! ## Threat Model
//!
//! | Threat | Mitigation |
//! |--------|------------|
//! | Key theft from disk | File permissions + TDX memory encryption |
//! | Key prediction | CSPRNG from OS entropy |
//! | Key reuse across VMs | Each VM generates unique key on first boot |
//!
//! ## Non-Goals
//!
//! This module does NOT handle:
//! - Key rotation (would require protocol changes)
//! - HSM/TPM integration (keys live in TDX-protected memory)
//! - Key backup/recovery (intentionally ephemeral per-VM identity)

use secp256k1::{Secp256k1, SecretKey};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::Path;
use tracing::info;

/// Node identity keypair for gossip protocol authentication.
///
/// The private key is stored in memory and persisted to disk. In a TDX environment,
/// memory is encrypted by the CPU, providing protection against physical attacks
/// and hypervisor snooping.
///
/// # Fields
///
/// - `private_key`: secp256k1 secret key (32 bytes). Public key derived on demand.
pub struct NodeKeypair {
    pub private_key: SecretKey,
}

impl NodeKeypair {
    /// Load existing keypair from disk, or generate and persist a new one.
    ///
    /// # Behavior
    ///
    /// - **File exists**: Load and validate (must be exactly 32 bytes, valid scalar)
    /// - **File missing**: Generate new keypair, create parent dirs, write with 0600 perms
    ///
    /// # Errors
    ///
    /// - File exists but wrong size or invalid secp256k1 scalar
    /// - Filesystem errors (permissions, disk full, etc.)
    pub fn load_or_generate<P: AsRef<Path>>(path: P) -> Result<Self, anyhow::Error> {
        let path = path.as_ref();

        if path.exists() {
            // Load existing
            info!("Loading node keypair from {:?}", path);
            let key_bytes = fs::read(path)?;

            if key_bytes.len() != 32 {
                anyhow::bail!(
                    "Invalid keypair file: expected 32 bytes, got {}",
                    key_bytes.len()
                );
            }

            let private_key = SecretKey::from_slice(&key_bytes)?;
            Ok(Self { private_key })
        } else {
            // Generate new
            info!("Generating new node keypair at {:?}", path);
            let secp = Secp256k1::new();
            let (private_key, _) = secp.generate_keypair(&mut rand::thread_rng());

            // Save to disk
            if let Some(parent) = path.parent() {
                fs::create_dir_all(parent)?;
            }
            fs::write(path, &private_key[..])?;

            // Set permissions (Unix only)
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                fs::set_permissions(path, fs::Permissions::from_mode(0o600))?;
            }

            info!("Node keypair generated and saved");
            Ok(Self { private_key })
        }
    }

    /// Compute this node's measurement hash from live TDX attestation.
    ///
    /// Generates a fresh TDX attestation quote and hashes all four RTMRs
    /// (RTMR0-3) to create a unique identifier for this node's software stack.
    /// This hash is used in gossip advertisements so peers can verify we're
    /// running trusted code before accepting our advertisements.
    ///
    /// # RTMR Contents (Intel TDX)
    ///
    /// - **RTMR0**: TDX module + SEAM loader measurements
    /// - **RTMR1**: TDVF (firmware) measurements  
    /// - **RTMR2**: OS kernel + initrd measurements
    /// - **RTMR3**: Application-layer measurements (guardian binary)
    ///
    /// # Returns
    ///
    /// Hex-encoded SHA256 hash of concatenated RTMRs (64 hex chars).
    ///
    /// # Errors
    ///
    /// Returns error if TDX attestation generation fails (not running in TDX,
    /// or TSM/configfs not available).
    pub fn compute_measurement_hash() -> Result<String, anyhow::Error> {
        // Generate attestation to get RTMRs
        let attestation = attestation::TdxAttestation::generate(&[0u8; 64])?;

        // Hash RTMRs
        let mut hasher = Sha256::new();
        hasher.update(&attestation.rtmr_state.rtmr0);
        hasher.update(&attestation.rtmr_state.rtmr1);
        hasher.update(&attestation.rtmr_state.rtmr2);
        hasher.update(&attestation.rtmr_state.rtmr3);

        Ok(hex::encode(hasher.finalize()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    #[test]
    fn test_keypair_generate() {
        let temp_dir = TempDir::new().unwrap();
        let key_path = temp_dir.path().join("node.key");

        let keypair = NodeKeypair::load_or_generate(&key_path).unwrap();

        // File should exist
        assert!(key_path.exists());

        // File should be 32 bytes
        let contents = fs::read(&key_path).unwrap();
        assert_eq!(contents.len(), 32);

        // Should be able to create public key
        let secp = Secp256k1::new();
        let _public_key = secp256k1::PublicKey::from_secret_key(&secp, &keypair.private_key);
    }

    #[test]
    fn test_keypair_load_existing() {
        let temp_dir = TempDir::new().unwrap();
        let key_path = temp_dir.path().join("node.key");

        // Generate first time
        let keypair1 = NodeKeypair::load_or_generate(&key_path).unwrap();
        let key1_bytes = keypair1.private_key[..].to_vec();

        // Load second time
        let keypair2 = NodeKeypair::load_or_generate(&key_path).unwrap();
        let key2_bytes = keypair2.private_key[..].to_vec();

        // Should be the same key
        assert_eq!(key1_bytes, key2_bytes);
    }

    #[test]
    fn test_keypair_invalid_file() {
        let temp_dir = TempDir::new().unwrap();
        let key_path = temp_dir.path().join("node.key");

        // Write invalid data
        fs::write(&key_path, b"invalid").unwrap();

        // Should fail to load
        let result = NodeKeypair::load_or_generate(&key_path);
        assert!(result.is_err());
    }

    #[test]
    #[cfg(unix)]
    fn test_keypair_permissions() {
        use std::os::unix::fs::PermissionsExt;

        let temp_dir = TempDir::new().unwrap();
        let key_path = temp_dir.path().join("node.key");

        NodeKeypair::load_or_generate(&key_path).unwrap();

        // Check permissions are 0o600 (read/write owner only)
        let metadata = fs::metadata(&key_path).unwrap();
        let permissions = metadata.permissions();
        assert_eq!(permissions.mode() & 0o777, 0o600);
    }

    #[test]
    fn test_keypair_creates_parent_directory() {
        let temp_dir = TempDir::new().unwrap();
        let key_path = temp_dir.path().join("subdir/nested/node.key");

        // Parent directories don't exist yet
        assert!(!key_path.parent().unwrap().exists());

        NodeKeypair::load_or_generate(&key_path).unwrap();

        // Should have created parent directories
        assert!(key_path.exists());
        assert!(key_path.parent().unwrap().exists());
    }
}
