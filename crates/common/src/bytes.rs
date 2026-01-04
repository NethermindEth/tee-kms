//! Fixed-size byte array types with hex serialization.

use serde::{Deserialize, Deserializer, Serialize, Serializer};
use std::fmt;

/// 48-byte array (used for TDX measurements like RTMR, mr_td, mr_seam).
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub struct Bytes48(pub [u8; 48]);

impl Bytes48 {
    /// Create from a byte slice. Panics if slice length != 48.
    #[must_use]
    pub fn from_slice(slice: &[u8]) -> Self {
        let mut arr = [0u8; 48];
        arr.copy_from_slice(slice);
        Self(arr)
    }

    /// Returns the inner byte array.
    #[must_use]
    pub const fn as_bytes(&self) -> &[u8; 48] {
        &self.0
    }

    /// Returns hex-encoded string.
    #[must_use]
    pub fn to_hex(&self) -> String {
        hex::encode(self.0)
    }

    #[must_use]
    pub fn from_hex(s: &str) -> Result<Self, hex::FromHexError> {
        let bytes = hex::decode(s)?;
        if bytes.len() != 48 {
            return Err(hex::FromHexError::InvalidStringLength);
        }
        Ok(Self::from_slice(&bytes))
    }
}

impl Default for Bytes48 {
    fn default() -> Self {
        Self([0u8; 48])
    }
}

impl From<[u8; 48]> for Bytes48 {
    fn from(arr: [u8; 48]) -> Self {
        Self(arr)
    }
}

impl From<Bytes48> for [u8; 48] {
    fn from(b: Bytes48) -> Self {
        b.0
    }
}

impl AsRef<[u8]> for Bytes48 {
    fn as_ref(&self) -> &[u8] {
        &self.0
    }
}

impl fmt::Debug for Bytes48 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "0x{}", self.to_hex())
    }
}

impl fmt::Display for Bytes48 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "0x{}", self.to_hex())
    }
}

impl Serialize for Bytes48 {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: Serializer,
    {
        serializer.serialize_str(&self.to_hex())
    }
}

impl<'de> Deserialize<'de> for Bytes48 {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: Deserializer<'de>,
    {
        let s = String::deserialize(deserializer)?;
        let s = s.strip_prefix("0x").unwrap_or(&s);
        let bytes = hex::decode(s).map_err(serde::de::Error::custom)?;
        if bytes.len() != 48 {
            return Err(serde::de::Error::custom(format!(
                "expected 48 bytes, got {}",
                bytes.len()
            )));
        }
        Ok(Self::from_slice(&bytes))
    }
}

/// 32-byte array (used for SHA256 hashes like measurement_id, platform_id).
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub struct Bytes32(pub [u8; 32]);

impl Bytes32 {
    /// Create from a byte slice. Panics if slice length != 32.
    #[must_use]
    pub fn from_slice(slice: &[u8]) -> Self {
        let mut arr = [0u8; 32];
        arr.copy_from_slice(slice);
        Self(arr)
    }

    /// Returns the inner byte array.
    #[must_use]
    pub const fn as_bytes(&self) -> &[u8; 32] {
        &self.0
    }

    /// Returns hex-encoded string.
    #[must_use]
    pub fn to_hex(&self) -> String {
        hex::encode(self.0)
    }

    #[must_use]
    pub fn from_hex(s: &str) -> Result<Self, hex::FromHexError> {
        let bytes = hex::decode(s)?;
        if bytes.len() != 32 {
            return Err(hex::FromHexError::InvalidStringLength);
        }
        Ok(Self::from_slice(&bytes))
    }
}

impl Default for Bytes32 {
    fn default() -> Self {
        Self([0u8; 32])
    }
}

impl From<[u8; 32]> for Bytes32 {
    fn from(arr: [u8; 32]) -> Self {
        Self(arr)
    }
}

impl From<Bytes32> for [u8; 32] {
    fn from(b: Bytes32) -> Self {
        b.0
    }
}

impl AsRef<[u8]> for Bytes32 {
    fn as_ref(&self) -> &[u8] {
        &self.0
    }
}

impl fmt::Debug for Bytes32 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "0x{}", self.to_hex())
    }
}

impl fmt::Display for Bytes32 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "0x{}", self.to_hex())
    }
}

impl Serialize for Bytes32 {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: Serializer,
    {
        serializer.serialize_str(&self.to_hex())
    }
}

impl<'de> Deserialize<'de> for Bytes32 {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: Deserializer<'de>,
    {
        let s = String::deserialize(deserializer)?;
        let s = s.strip_prefix("0x").unwrap_or(&s);
        let bytes = hex::decode(s).map_err(serde::de::Error::custom)?;
        if bytes.len() != 32 {
            return Err(serde::de::Error::custom(format!(
                "expected 32 bytes, got {}",
                bytes.len()
            )));
        }
        Ok(Self::from_slice(&bytes))
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub struct Bytes64(pub [u8; 64]);

impl Bytes64 {
    /// Create from a byte slice. Panics if slice length != 64.
    #[must_use]
    pub fn from_slice(slice: &[u8]) -> Self {
        let mut arr = [0u8; 64];
        arr.copy_from_slice(slice);
        Self(arr)
    }

    /// Returns the inner byte array.
    #[must_use]
    pub const fn as_bytes(&self) -> &[u8; 64] {
        &self.0
    }

    /// Returns hex-encoded string.
    #[must_use]
    pub fn to_hex(&self) -> String {
        hex::encode(self.0)
    }

    #[must_use]
    pub fn from_hex(s: &str) -> Result<Self, hex::FromHexError> {
        let bytes = hex::decode(s)?;
        if bytes.len() != 64 {
            return Err(hex::FromHexError::InvalidStringLength);
        }
        Ok(Self::from_slice(&bytes))
    }
}

impl Default for Bytes64 {
    fn default() -> Self {
        Self([0u8; 64])
    }
}

impl From<[u8; 64]> for Bytes64 {
    fn from(arr: [u8; 64]) -> Self {
        Self(arr)
    }
}

impl From<Bytes64> for [u8; 64] {
    fn from(b: Bytes64) -> Self {
        b.0
    }
}

impl AsRef<[u8]> for Bytes64 {
    fn as_ref(&self) -> &[u8] {
        &self.0
    }
}

impl fmt::Debug for Bytes64 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "0x{}", self.to_hex())
    }
}

impl fmt::Display for Bytes64 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "0x{}", self.to_hex())
    }
}

impl Serialize for Bytes64 {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: Serializer,
    {
        serializer.serialize_str(&self.to_hex())
    }
}

impl<'de> Deserialize<'de> for Bytes64 {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: Deserializer<'de>,
    {
        let s = String::deserialize(deserializer)?;
        let s = s.strip_prefix("0x").unwrap_or(&s);
        let bytes = hex::decode(s).map_err(serde::de::Error::custom)?;
        if bytes.len() != 64 {
            return Err(serde::de::Error::custom(format!(
                "expected 64 bytes, got {}",
                bytes.len()
            )));
        }
        Ok(Self::from_slice(&bytes))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_bytes48_roundtrip() {
        let original = Bytes48([42u8; 48]);
        let json = serde_json::to_string(&original).unwrap();
        let restored: Bytes48 = serde_json::from_str(&json).unwrap();
        assert_eq!(original, restored);
    }

    #[test]
    fn test_bytes32_roundtrip() {
        let original = Bytes32([42u8; 32]);
        let json = serde_json::to_string(&original).unwrap();
        let restored: Bytes32 = serde_json::from_str(&json).unwrap();
        assert_eq!(original, restored);
    }

    #[test]
    fn test_bytes48_hex_prefix() {
        let b = Bytes48([0u8; 48]);
        let json = format!("\"0x{}\"", "00".repeat(48));
        let restored: Bytes48 = serde_json::from_str(&json).unwrap();
        assert_eq!(b, restored);
    }

    #[test]
    fn test_bytes64_roundtrip() {
        let original = Bytes64([42u8; 64]);
        let json = serde_json::to_string(&original).unwrap();
        let restored: Bytes64 = serde_json::from_str(&json).unwrap();
        assert_eq!(original, restored);
    }

    #[test]
    fn test_bytes64_hex_prefix() {
        let b = Bytes64([0u8; 64]);
        let json = format!("\"0x{}\"", "00".repeat(64));
        let restored: Bytes64 = serde_json::from_str(&json).unwrap();
        assert_eq!(b, restored);
    }
}
