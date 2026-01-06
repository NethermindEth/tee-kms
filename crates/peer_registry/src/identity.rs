//! TEE instance identity types.
//!
//! Unique instance identifiers extracted from attestation evidence:
//! - **TDX**: Client-provided random bytes in `REPORTDATA[32:64]`
//! - **SEV-SNP**: Firmware-generated `REPORT_ID` (32 bytes)

use std::fmt;

/// Unique instance identity (32 bytes).
///
/// For TDX, this is extracted from `REPORTDATA[32:64]`.
/// For SEV-SNP, this is the `REPORT_ID` field.
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub struct InstanceId([u8; 32]);

impl InstanceId {
    /// Create from raw bytes.
    #[must_use]
    pub fn from_bytes(bytes: [u8; 32]) -> Self {
        Self(bytes)
    }

    /// Create from a slice (must be exactly 32 bytes).
    pub fn from_slice(slice: &[u8]) -> Result<Self, &'static str> {
        if slice.len() != 32 {
            return Err("InstanceId must be exactly 32 bytes");
        }
        let mut bytes = [0u8; 32];
        bytes.copy_from_slice(slice);
        Ok(Self(bytes))
    }

    /// Parse from hex string.
    pub fn from_hex(hex: &str) -> Result<Self, hex::FromHexError> {
        let bytes = hex::decode(hex)?;
        if bytes.len() != 32 {
            return Err(hex::FromHexError::InvalidStringLength);
        }
        let mut arr = [0u8; 32];
        arr.copy_from_slice(&bytes);
        Ok(Self(arr))
    }

    /// Check if all bytes are zero.
    #[must_use]
    pub fn is_zero(&self) -> bool {
        self.0.iter().all(|&b| b == 0)
    }

    /// Get as byte slice.
    #[must_use]
    pub fn as_bytes(&self) -> &[u8; 32] {
        &self.0
    }

    /// Convert to hex string.
    #[must_use]
    pub fn to_hex(&self) -> String {
        hex::encode(self.0)
    }

    /// Short hex for logging (first 8 chars).
    #[must_use]
    pub fn short(&self) -> String {
        hex::encode(&self.0[..4])
    }
}

impl fmt::Debug for InstanceId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "InstanceId({})", self.short())
    }
}

impl fmt::Display for InstanceId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.short())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_instance_id_from_bytes() {
        let bytes = [0xAB; 32];
        let id = InstanceId::from_bytes(bytes);
        assert_eq!(id.as_bytes(), &bytes);
    }

    #[test]
    fn test_instance_id_from_slice() {
        let slice = [0xCD; 32];
        let id = InstanceId::from_slice(&slice).unwrap();
        assert_eq!(id.as_bytes(), &slice);
    }

    #[test]
    fn test_instance_id_from_slice_wrong_length() {
        let slice = [0u8; 16];
        assert!(InstanceId::from_slice(&slice).is_err());
    }

    #[test]
    fn test_instance_id_is_zero() {
        let zero = InstanceId::from_bytes([0u8; 32]);
        assert!(zero.is_zero());

        let nonzero = InstanceId::from_bytes([1u8; 32]);
        assert!(!nonzero.is_zero());
    }

    #[test]
    fn test_instance_id_hex_roundtrip() {
        let original = InstanceId::from_bytes([0xDE; 32]);
        let hex = original.to_hex();
        let parsed = InstanceId::from_hex(&hex).unwrap();
        assert_eq!(original, parsed);
    }

    #[test]
    fn test_instance_id_short() {
        let id = InstanceId::from_bytes([0xAB; 32]);
        assert_eq!(id.short(), "abababab");
    }

    #[test]
    fn test_instance_id_hash_eq() {
        use std::collections::HashSet;

        let id1 = InstanceId::from_bytes([1u8; 32]);
        let id2 = InstanceId::from_bytes([1u8; 32]);
        let id3 = InstanceId::from_bytes([2u8; 32]);

        assert_eq!(id1, id2);
        assert_ne!(id1, id3);

        let mut set = HashSet::new();
        set.insert(id1);
        assert!(set.contains(&id2));
        assert!(!set.contains(&id3));
    }
}
