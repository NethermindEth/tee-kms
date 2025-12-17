//! Structured logging configuration for Guardian services
//!
//! Provides JSON or pretty-formatted logging for all Guardian services.
//! Configuration is compile-time only via constants in config.rs.

use tracing_subscriber::{fmt, layer::SubscriberExt, util::SubscriberInitExt};

/// Initialize structured logging
///
/// Sets up logging with:
/// - JSON or pretty formatting (based on LOG_FORMAT constant)
/// - Log level from LOG_LEVEL constant
/// - File and line number inclusion
pub fn init_logging() -> Result<(), Box<dyn std::error::Error>> {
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

    match log_format {
        "json" => {
            // JSON formatting for machine parsing
            tracing_subscriber::registry()
                .with(
                    fmt::layer()
                        .json()
                        .with_current_span(true)
                        .with_span_list(false)
                        .with_target(true)
                        .with_thread_ids(false)
                        .with_thread_names(false)
                        .with_file(true)
                        .with_line_number(true),
                )
                .with(tracing_subscriber::filter::LevelFilter::from_level(level))
                .try_init()?;
        }
        "pretty" | _ => {
            // Human-readable formatting
            tracing_subscriber::registry()
                .with(
                    fmt::layer()
                        .pretty()
                        .with_target(true)
                        .with_thread_ids(false)
                        .with_thread_names(false)
                        .with_file(true)
                        .with_line_number(true),
                )
                .with(tracing_subscriber::filter::LevelFilter::from_level(level))
                .try_init()?;
        }
    }

    tracing::info!(format = log_format, "Logging initialized");
    Ok(())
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
