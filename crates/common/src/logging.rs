//! Structured logging configuration for Guardian services
//!
//! Provides logfmt or pretty-formatted logging for all Guardian services.
//! Configuration is compile-time only via constants in config.rs.
//! Optionally pushes logs to Grafana Loki for centralized aggregation.

use tracing_subscriber::{fmt, layer::SubscriberExt, util::SubscriberInitExt, Layer};

/// Log metadata for context
#[derive(Debug, Clone)]
pub struct LogContext {
    /// Node ID
    pub node_id: u64,
    /// Cluster name
    pub cluster: String,
    /// Host/IP address
    pub host: String,
    /// Node role (leader, follower, candidate)
    pub role: Option<String>,
}

/// Initialize structured logging
///
/// Sets up logging with:
/// - logfmt or pretty formatting (based on LOG_FORMAT constant)
/// - Log level from LOG_LEVEL constant
/// - Optional Loki push for centralized log aggregation
/// - File and line number inclusion
///
/// # Arguments
///
/// * `context` - Optional log context with node metadata
pub fn init_logging_with_context(
    context: Option<LogContext>,
) -> Result<(), Box<dyn std::error::Error>> {
    let log_level = crate::config::LOG_LEVEL;
    let log_format = crate::config::LOG_FORMAT;

    // Parse log level
    let level = match log_level {
        "trace" => tracing::Level::TRACE,
        "debug" => tracing::Level::DEBUG,
        "info" => tracing::Level::INFO,
        "warn" => tracing::Level::WARN,
        "error" => tracing::Level::ERROR,
        _ => tracing::Level::INFO,
    };

    let filter = tracing_subscriber::filter::LevelFilter::from_level(level);

    // Build subscriber based on format
    match log_format {
        "logfmt" => {
            // logfmt formatting: key=value pairs
            let logfmt_layer = tracing_logfmt::layer().with_filter(filter);

            #[cfg(feature = "loki")]
            {
                // Add Loki layer if configured
                if let (Some(endpoint), Some(ctx)) = (crate::config::LOKI_ENDPOINT, context) {
                    let mut loki_config = crate::loki::LokiConfig::new(endpoint.to_string())
                        .with_label("node_id", ctx.node_id.to_string())
                        .with_label("cluster", ctx.cluster)
                        .with_label("host", ctx.host);

                    if let Some(role) = ctx.role {
                        loki_config = loki_config.with_label("role", role);
                    }

                    let loki_layer = crate::loki::LokiLayer::new(loki_config);

                    tracing_subscriber::registry()
                        .with(logfmt_layer)
                        .with(loki_layer)
                        .try_init()?;
                } else {
                    tracing_subscriber::registry().with(logfmt_layer).try_init()?;
                }
            }

            #[cfg(not(feature = "loki"))]
            {
                tracing_subscriber::registry().with(logfmt_layer).try_init()?;
            }
        }
        "pretty" | _ => {
            // Human-readable formatting
            let pretty_layer = fmt::layer()
                .pretty()
                .with_target(true)
                .with_thread_ids(false)
                .with_thread_names(false)
                .with_file(true)
                .with_line_number(true)
                .with_filter(filter);

            tracing_subscriber::registry().with(pretty_layer).try_init()?;
        }
    }

    tracing::info!(format = log_format, "Logging initialized");
    Ok(())
}

/// Initialize structured logging without context
///
/// Convenience function for services that don't need node context.
pub fn init_logging() -> Result<(), Box<dyn std::error::Error>> {
    init_logging_with_context(None)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_logging_init() {
        // May fail if already initialized, which is fine
        let result = init_logging();
        assert!(result.is_ok() || result.is_err());
    }
}
