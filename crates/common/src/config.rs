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

/// Consensus service API bind address
pub const CONSENSUS_API_BIND_ADDR: &str = "0.0.0.0";
/// Consensus service API port
pub const CONSENSUS_API_PORT: u16 = 8444;

/// Default log level (trace, debug, info, warn, error)
pub const LOG_LEVEL: &str = "info";
/// Log format: "json" for structured logging, "pretty" for human-readable
pub const LOG_FORMAT: &str = "json";
/// Log destination: "stdout" or HTTP endpoint for log aggregation
/// Example: "http://loki.internal:3100/loki/api/v1/push"
pub const LOG_PUSH_ENDPOINT: Option<&str> = None; // Set to Some("http://...") to enable push
/// Log push batch size (number of log entries before pushing)
pub const LOG_PUSH_BATCH_SIZE: usize = 100;
/// Log push interval in milliseconds
pub const LOG_PUSH_INTERVAL_MS: u64 = 5000;

/// Metrics endpoint path
pub const METRICS_ENDPOINT_PATH: &str = "/metrics";
/// Metrics collection interval in seconds
pub const METRICS_COLLECTION_INTERVAL_SECS: u64 = 15;
/// Enable metrics histogram buckets for latency measurements
pub const METRICS_ENABLE_HISTOGRAMS: bool = true;

/// TDX guest device path
pub const TDX_GUEST_DEVICE: &str = "/dev/tdx_guest";
/// TDX TSM report path
pub const TDX_TSM_REPORT_PATH: &str = "/sys/kernel/config/tsm/report";
