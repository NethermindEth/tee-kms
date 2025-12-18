//! Loki log aggregation layer
//!
//! Provides a tracing-subscriber layer that pushes logs to Grafana Loki
//! in batches for centralized log aggregation.

#[cfg(feature = "loki")]
use std::{
    collections::HashMap,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
    time::{Duration, SystemTime, UNIX_EPOCH},
};

#[cfg(feature = "loki")]
use serde::{Deserialize, Serialize};

#[cfg(feature = "loki")]
use tracing::Subscriber;

#[cfg(feature = "loki")]
use tracing_subscriber::{layer::Context, registry::LookupSpan, Layer};

/// Loki push API request format
#[cfg(feature = "loki")]
#[derive(Debug, Serialize, Deserialize)]
struct LokiRequest {
    streams: Vec<LokiStream>,
}

#[cfg(feature = "loki")]
#[derive(Debug, Serialize, Deserialize)]
struct LokiStream {
    stream: HashMap<String, String>,
    values: Vec<(String, String)>,
}

/// Buffered log entry waiting to be pushed
#[cfg(feature = "loki")]
#[derive(Debug, Clone)]
struct LogEntry {
    timestamp_ns: String,
    message: String,
    labels: HashMap<String, String>,
}

/// Loki layer configuration
#[cfg(feature = "loki")]
#[derive(Debug, Clone)]
pub struct LokiConfig {
    /// Loki endpoint URL (e.g., "http://loki:3100/loki/api/v1/push")
    pub endpoint: String,
    /// Static labels to attach to all logs
    pub labels: HashMap<String, String>,
    /// Maximum batch size before forcing a push
    pub batch_size: usize,
    /// Maximum time to wait before forcing a push
    pub flush_interval: Duration,
}

#[cfg(feature = "loki")]
impl LokiConfig {
    /// Create a new Loki configuration
    pub fn new(endpoint: String) -> Self {
        Self {
            endpoint,
            labels: HashMap::new(),
            batch_size: crate::config::LOG_PUSH_BATCH_SIZE,
            flush_interval: Duration::from_millis(crate::config::LOG_PUSH_INTERVAL_MS),
        }
    }

    /// Add a static label to all logs
    pub fn with_label(mut self, key: impl Into<String>, value: impl Into<String>) -> Self {
        self.labels.insert(key.into(), value.into());
        self
    }
}

/// Loki tracing layer
#[cfg(feature = "loki")]
pub struct LokiLayer {
    config: LokiConfig,
    buffer: Arc<Mutex<Vec<LogEntry>>>,
    client: reqwest::Client,
    shutdown: Arc<AtomicBool>,
}

#[cfg(feature = "loki")]
impl LokiLayer {
    /// Create a new Loki layer with the given configuration
    pub fn new(config: LokiConfig) -> Self {
        let buffer = Arc::new(Mutex::new(Vec::new()));
        let shutdown = Arc::new(AtomicBool::new(false));

        // Spawn background task to flush logs periodically
        let flush_buffer = Arc::clone(&buffer);
        let flush_config = config.clone();
        let flush_shutdown = Arc::clone(&shutdown);

        tokio::spawn(async move {
            let client = reqwest::Client::builder()
                .timeout(Duration::from_secs(10))
                .build()
                .unwrap_or_default();

            while !flush_shutdown.load(Ordering::Relaxed) {
                tokio::time::sleep(flush_config.flush_interval).await;

                // Flush buffer
                let entries = {
                    let mut buf = flush_buffer.lock().unwrap();
                    if buf.is_empty() {
                        continue;
                    }
                    std::mem::take(&mut *buf)
                };

                if let Err(e) = Self::push_logs(&client, &flush_config, entries).await {
                    tracing::warn!("Failed to push logs to Loki: {}", e);
                }
            }
        });

        Self {
            config,
            buffer,
            client: reqwest::Client::builder()
                .timeout(Duration::from_secs(10))
                .build()
                .unwrap_or_default(),
            shutdown,
        }
    }

    /// Push logs to Loki
    async fn push_logs(
        client: &reqwest::Client,
        config: &LokiConfig,
        entries: Vec<LogEntry>,
    ) -> Result<(), Box<dyn std::error::Error>> {
        if entries.is_empty() {
            return Ok(());
        }

        // Group entries by labels into streams
        let mut streams_map: HashMap<Vec<(String, String)>, Vec<(String, String)>> =
            HashMap::new();

        for entry in entries {
            let mut labels: Vec<(String, String)> = entry.labels.into_iter().collect();
            labels.sort_by(|a, b| a.0.cmp(&b.0)); // Sort for consistent grouping

            streams_map
                .entry(labels)
                .or_insert_with(Vec::new)
                .push((entry.timestamp_ns, entry.message));
        }

        // Convert to Loki format
        let streams: Vec<LokiStream> = streams_map
            .into_iter()
            .map(|(labels, values)| LokiStream {
                stream: labels.into_iter().collect(),
                values,
            })
            .collect();

        let request = LokiRequest { streams };

        // Send to Loki
        let response = client
            .post(&config.endpoint)
            .header("Content-Type", "application/json")
            .json(&request)
            .send()
            .await?;

        if !response.status().is_success() {
            let status = response.status();
            let body = response.text().await.unwrap_or_default();
            return Err(format!("Loki returned {}: {}", status, body).into());
        }

        Ok(())
    }

    /// Add a log entry to the buffer
    fn add_entry(&self, entry: LogEntry) {
        let should_flush = {
            let mut buffer = self.buffer.lock().unwrap();
            buffer.push(entry);
            buffer.len() >= self.config.batch_size
        };

        if should_flush {
            self.flush_now();
        }
    }

    /// Flush the buffer immediately
    fn flush_now(&self) {
        let entries = {
            let mut buffer = self.buffer.lock().unwrap();
            if buffer.is_empty() {
                return;
            }
            std::mem::take(&mut *buffer)
        };

        let client = self.client.clone();
        let config = self.config.clone();

        tokio::spawn(async move {
            if let Err(e) = Self::push_logs(&client, &config, entries).await {
                tracing::warn!("Failed to push logs to Loki: {}", e);
            }
        });
    }
}

#[cfg(feature = "loki")]
impl Drop for LokiLayer {
    fn drop(&mut self) {
        self.shutdown.store(true, Ordering::Relaxed);
        self.flush_now();
    }
}

#[cfg(feature = "loki")]
impl<S> Layer<S> for LokiLayer
where
    S: Subscriber + for<'a> LookupSpan<'a>,
{
    fn on_event(&self, event: &tracing::Event<'_>, _ctx: Context<'_, S>) {
        use tracing_subscriber::field::Visit;

        // Format timestamp in nanoseconds
        let timestamp_ns = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos()
            .to_string();

        // Collect event fields
        struct FieldVisitor {
            message: String,
            fields: HashMap<String, String>,
        }

        impl Visit for FieldVisitor {
            fn record_debug(&mut self, field: &tracing::field::Field, value: &dyn std::fmt::Debug) {
                if field.name() == "message" {
                    self.message = format!("{:?}", value);
                } else {
                    self.fields
                        .insert(field.name().to_string(), format!("{:?}", value));
                }
            }
        }

        let mut visitor = FieldVisitor {
            message: String::new(),
            fields: HashMap::new(),
        };

        event.record(&mut visitor);

        // Build log message in logfmt style
        let level = event.metadata().level();
        let target = event.metadata().target();

        let mut log_parts = vec![
            format!("level={}", level),
            format!("target={}", target),
        ];

        if !visitor.message.is_empty() {
            log_parts.push(format!("msg={}", visitor.message));
        }

        for (key, value) in visitor.fields {
            log_parts.push(format!("{}={}", key, value));
        }

        let log_message = log_parts.join(" ");

        // Combine static labels with level
        let mut labels = self.config.labels.clone();
        labels.insert("level".to_string(), level.to_string());

        let entry = LogEntry {
            timestamp_ns,
            message: log_message,
            labels,
        };

        self.add_entry(entry);
    }
}

#[cfg(test)]
#[cfg(feature = "loki")]
mod tests {
    use super::*;

    #[test]
    fn test_loki_config_builder() {
        let config = LokiConfig::new("http://loki:3100/loki/api/v1/push".to_string())
            .with_label("node_id", "1")
            .with_label("cluster", "test");

        assert_eq!(config.endpoint, "http://loki:3100/loki/api/v1/push");
        assert_eq!(config.labels.get("node_id"), Some(&"1".to_string()));
        assert_eq!(config.labels.get("cluster"), Some(&"test".to_string()));
    }

    #[tokio::test]
    async fn test_loki_request_format() {
        let mut labels = HashMap::new();
        labels.insert("job".to_string(), "guardian".to_string());
        labels.insert("node_id".to_string(), "1".to_string());

        let stream = LokiStream {
            stream: labels,
            values: vec![
                ("1234567890000000000".to_string(), "level=info msg=test".to_string()),
            ],
        };

        let request = LokiRequest {
            streams: vec![stream],
        };

        let json = serde_json::to_string(&request).unwrap();
        assert!(json.contains("streams"));
        assert!(json.contains("level=info"));
    }
}
