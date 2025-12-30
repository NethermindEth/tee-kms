//! Node Keypair Management
//!
//! Manages secp256k1 keypairs for signing gossip advertisements.
//! Keypairs are generated on first boot and persisted to disk.

use secp256k1::{Secp256k1, SecretKey};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::Path;
use tracing::info;

/// Node keypair for signing gossip messages
pub struct NodeKeypair {
    pub private_key: SecretKey,
}

impl NodeKeypair {
    /// Load keypair from disk, or generate new one if it doesn't exist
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

    /// Compute own measurement hash for advertisements
    ///
    /// Generates a TDX attestation and hashes all RTMRs to create
    /// a unique identifier for this node's software configuration.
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
