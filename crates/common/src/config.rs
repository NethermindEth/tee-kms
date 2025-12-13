//! Guardian Configuration - Compile-time constants

/// Measurement registry endpoint URL
pub const MEASUREMENT_REGISTRY_URL: &str = "http://measurement-registry.guardian.local:9000";
/// Measurement registry request timeout in seconds
pub const MEASUREMENT_REGISTRY_TIMEOUT_SECS: u64 = 30;

/// Attestation service bind address
pub const ATTESTATION_SERVICE_BIND_ADDR: &str = "0.0.0.0";
/// Attestation service port
pub const ATTESTATION_SERVICE_PORT: u16 = 8443;
/// Attestation service maximum request size in bytes
pub const ATTESTATION_SERVICE_MAX_REQUEST_SIZE: usize = 1024 * 1024; // 1MB
/// Attestation service request timeout in seconds
pub const ATTESTATION_SERVICE_REQUEST_TIMEOUT_SECS: u64 = 30;

/// Default log level
pub const LOG_LEVEL: &str = "info";

/// TDX guest device path
pub const TDX_GUEST_DEVICE: &str = "/dev/tdx_guest";
/// TDX TSM report path
pub const TDX_TSM_REPORT_PATH: &str = "/sys/kernel/config/tsm/report";
