//! Structured logging with file-based and OpenObserve push layers

use serde::Serialize;
use std::collections::HashMap;
use std::fmt::Write as _;
use std::fs::{File, OpenOptions};
use std::io::{BufWriter, Write as IoWrite, Seek, SeekFrom};
use std::sync::{Arc, Mutex, RwLock};
use std::time::{SystemTime, UNIX_EPOCH};
use tracing::Subscriber;
use tracing::field::Field;
use tracing_subscriber::{layer::SubscriberExt, util::SubscriberInitExt, Layer};
use tracing_subscriber::field::Visit;

/// Dynamic log context for tests
static LOG_CONTEXT: once_cell::sync::Lazy<Arc<RwLock<HashMap<String, String>>>> =
    once_cell::sync::Lazy::new(|| Arc::new(RwLock::new(HashMap::new())));

/// Set log context (for tests)
pub fn set_log_context(key: String, value: Option<String>) {
    let mut ctx = LOG_CONTEXT.write().unwrap();
    match value {
        Some(v) if !v.is_empty() => {
            ctx.insert(key, v);
        }
        _ => {
            ctx.remove(&key);
        }
    }
}

/// Get log context (for tests)
pub fn get_log_context() -> HashMap<String, String> {
    LOG_CONTEXT.read().unwrap().clone()
}

/// Helper to quote logfmt value if needed
fn quote_logfmt_value(val: &str) -> String {
    if val.contains([' ', '=', '"']) {
        format!("\"{}\"", val.replace('"', "\\\""))
    } else {
        val.to_string()
    }
}

/// Visitor to collect event fields, filtering out tracing metadata
struct FieldCollector {
    message: String,
    fields: Vec<(String, String)>,
}

impl FieldCollector {
    fn new() -> Self {
        Self {
            message: String::new(),
            fields: Vec::new(),
        }
    }
}

impl Visit for FieldCollector {
    fn record_debug(&mut self, field: &Field, value: &dyn std::fmt::Debug) {
        let name = field.name();
        
        // Skip internal tracing metadata (log.target, log.module_path, log.file, log.line)
        if name.starts_with("log.") {
            return;
        }
        
        let val = format!("{:?}", value).trim_matches('"').to_string();
        
        if name == "message" {
            self.message = val;
        } else {
            self.fields.push((name.to_string(), val));
        }
    }
}

/// File-based logfmt layer with LOG_CONTEXT support and automatic rotation
struct FileLogLayer {
    writer: Arc<Mutex<BufWriter<File>>>,
    file_path: String,
    max_size_bytes: u64,
}

impl FileLogLayer {
    fn new(file_path: String, max_size_mb: u64) -> Result<Self, std::io::Error> {
        // Create parent directory if it doesn't exist
        if let Some(parent) = std::path::Path::new(&file_path).parent() {
            std::fs::create_dir_all(parent)?;
        }
        
        let file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&file_path)?;
        
        let writer = BufWriter::new(file);
        
        Ok(Self {
            writer: Arc::new(Mutex::new(writer)),
            file_path,
            max_size_bytes: max_size_mb * 1024 * 1024,
        })
    }
    
    fn check_and_rotate(&self) -> Result<(), std::io::Error> {
        let writer = self.writer.lock().unwrap();
        let file = writer.get_ref();
        let metadata = file.metadata()?;
        
        if metadata.len() > self.max_size_bytes {
            // Truncate file to last 50% of max size to avoid frequent rotations
            let keep_size = self.max_size_bytes / 2;
            let skip_size = metadata.len() - keep_size;
            
            // Read the last portion of the file
            let mut file_ref = file.try_clone()?;
            file_ref.seek(SeekFrom::Start(skip_size))?;
            
            let mut buffer = Vec::new();
            std::io::Read::read_to_end(&mut file_ref, &mut buffer)?;
            
            // Find first newline to avoid partial log entries
            if let Some(newline_pos) = buffer.iter().position(|&b| b == b'\n') {
                buffer.drain(..=newline_pos);
            }
            
            // Reopen file in write mode (truncate) and write back the kept portion
            drop(writer); // Release the lock
            
            let mut new_file = OpenOptions::new()
                .write(true)
                .truncate(true)
                .open(&self.file_path)?;
            
            new_file.write_all(&buffer)?;
            new_file.flush()?;
            
            // Reopen in append mode
            let file = OpenOptions::new()
                .create(true)
                .append(true)
                .open(&self.file_path)?;
            
            *self.writer.lock().unwrap() = BufWriter::new(file);
        }
        
        Ok(())
    }
    
    fn write_log(&self, output: &str) {
        let mut retry_count = 0;
        const MAX_RETRIES: u32 = 3;
        
        loop {
            // Check for rotation before writing
            if let Err(e) = self.check_and_rotate() {
                eprintln!("Failed to rotate log file: {}", e);
            }
            
            let result = {
                let mut writer = self.writer.lock().unwrap();
                writeln!(writer, "{}", output)
                    .and_then(|_| writer.flush())
            };
            
            match result {
                Ok(_) => break,
                Err(e) => {
                    retry_count += 1;
                    if retry_count >= MAX_RETRIES {
                        eprintln!("Failed to write log after {} retries: {}", MAX_RETRIES, e);
                        break;
                    }
                    eprintln!("Failed to write log (retry {}/{}): {}", retry_count, MAX_RETRIES, e);
                    std::thread::sleep(std::time::Duration::from_millis(100));
                }
            }
        }
    }
}

impl<S> Layer<S> for FileLogLayer
where
    S: Subscriber + for<'a> tracing_subscriber::registry::LookupSpan<'a>,
{
    fn on_event(&self, event: &tracing::Event<'_>, _ctx: tracing_subscriber::layer::Context<'_, S>) {
        let mut output = String::with_capacity(256);
        
        // 1. Timestamp (ISO8601 format)
        let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap();
        let datetime = chrono::DateTime::from_timestamp(now.as_secs() as i64, now.subsec_nanos())
            .unwrap_or_else(|| chrono::DateTime::from_timestamp(0, 0).unwrap());
        let _ = write!(output, "time={}", datetime.format("%Y-%m-%dT%H:%M:%S%.9fZ"));
        
        // 2. Level
        let _ = write!(output, " level={}", event.metadata().level().as_str());
        
        // 3. Collect event fields using proper visitor
        let mut visitor = FieldCollector::new();
        event.record(&mut visitor);
        
        // 4. Message (immediately after level for hl rendering)
        if !visitor.message.is_empty() {
            let _ = write!(output, " message={}", quote_logfmt_value(&visitor.message));
        }
        
        // 5. LOG_CONTEXT (test-id, etc.)
        for (key, val) in get_log_context() {
            let _ = write!(output, " {}={}", key, quote_logfmt_value(&val));
        }
        
        // 6. Custom fields
        for (key, val) in visitor.fields {
            let _ = write!(output, " {}={}", key, quote_logfmt_value(&val));
        }
        
        self.write_log(&output);
    }
}

/// OpenObserve log entry
#[derive(Serialize)]
struct LogEntry {
    #[serde(rename = "_timestamp")]
    timestamp: i64,
    level: String,
    #[serde(rename = "host-id")]
    host_id: String,
    message: String,
    #[serde(flatten)]
    fields: HashMap<String, String>,
}

/// OpenObserve push layer
struct OpenObserveLayer {
    host_id: String,
    buffer: Mutex<Vec<LogEntry>>,
    sender: tokio::sync::mpsc::UnboundedSender<Vec<LogEntry>>,
}

impl OpenObserveLayer {
    fn new(endpoint: &str, org: &str, stream: &str, user: &str, password: &str, host_id: String) -> Self {
        let url = format!("{}/api/{}/{}/_json", endpoint, org, stream);
        let auth = base64::Engine::encode(&base64::engine::general_purpose::STANDARD, format!("{}:{}", user, password));
        
        // Create channel for sending logs to worker
        let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel::<Vec<LogEntry>>();
        
        // Spawn worker task that owns the HTTP client
        tokio::spawn(async move {
            let client = reqwest::Client::builder()
                .timeout(std::time::Duration::from_secs(10))
                .build()
                .expect("Failed to create HTTP client");
            
            while let Some(logs) = rx.recv().await {
                if let Err(e) = client
                    .post(&url)
                    .header("Authorization", format!("Basic {}", auth))
                    .json(&logs)
                    .send()
                    .await
                {
                    eprintln!("Failed to push logs to OpenObserve: {}", e);
                }
            }
        });
        
        Self {
            host_id,
            buffer: Mutex::new(Vec::new()),
            sender: tx,
        }
    }
    
    fn flush_buffer(&self) {
        let mut buf = self.buffer.lock().unwrap();
        if buf.is_empty() {
            return;
        }
        
        let logs = std::mem::take(&mut *buf);
        if self.sender.send(logs).is_err() {
            eprintln!("Log worker task has stopped");
        }
    }
}

impl<S> Layer<S> for OpenObserveLayer
where
    S: Subscriber + for<'a> tracing_subscriber::registry::LookupSpan<'a>,
{
    fn on_event(&self, event: &tracing::Event<'_>, _ctx: tracing_subscriber::layer::Context<'_, S>) {
        // Collect fields using proper visitor (filters out log.* metadata)
        let mut visitor = FieldCollector::new();
        event.record(&mut visitor);
        
        // Convert fields vec to HashMap and add log context
        let mut fields: HashMap<String, String> = visitor.fields.into_iter().collect();
        fields.extend(get_log_context());
        
        // Create log entry: timestamp, level, host-id, message, fields (contains log-context)
        let entry = LogEntry {
            timestamp: SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_micros() as i64,
            level: event.metadata().level().to_string(),
            host_id: self.host_id.clone(),
            message: visitor.message,
            fields,
        };
        
        // Buffer and flush when full
        let mut buf = self.buffer.lock().unwrap();
        buf.push(entry);
        
        if buf.len() >= 50 {
            drop(buf); // Release lock before flushing
            self.flush_buffer();
        }
    }
}

/// Initialize logging with host-id
pub fn init_logging(host_id: String) -> Result<(), Box<dyn std::error::Error>> {
    let level = match crate::config::LOG_LEVEL {
        "trace" => tracing::Level::TRACE,
        "debug" => tracing::Level::DEBUG,
        "info" => tracing::Level::INFO,
        "warn" => tracing::Level::WARN,
        "error" => tracing::Level::ERROR,
        _ => tracing::Level::INFO,
    };
    
    let filter = tracing_subscriber::filter::LevelFilter::from_level(level);
    
    // Create file-based layer (without host-id, includes LOG_CONTEXT)
    let file_layer = match FileLogLayer::new(
        crate::config::LOG_FILE_PATH.to_string(),
        crate::config::MAX_LOG_FILE_SIZE_MB,
    ) {
        Ok(layer) => Some(layer.with_filter(filter)),
        Err(e) => {
            eprintln!("Failed to initialize file logging: {}", e);
            None
        }
    };
    
    // Create OpenObserve layer if configured (with host-id)
    let oo_layer = crate::config::OPENOBSERVE_ENDPOINT.map(|endpoint| {
        OpenObserveLayer::new(
            endpoint,
            crate::config::OPENOBSERVE_ORG,
            crate::config::OPENOBSERVE_STREAM,
            crate::config::OPENOBSERVE_USER,
            crate::config::OPENOBSERVE_PASSWORD,
            host_id,
        )
    });
    
    // Initialize subscriber with available layers
    match (file_layer, oo_layer) {
        (Some(file), Some(oo)) => {
            tracing_subscriber::registry().with(file).with(oo).try_init()?;
        }
        (Some(file), None) => {
            tracing_subscriber::registry().with(file).try_init()?;
        }
        (None, Some(oo)) => {
            tracing_subscriber::registry().with(oo).try_init()?;
        }
        (None, None) => {
            return Err("No logging layers available".into());
        }
    }
    
    tracing::info!("Logging initialized");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use tracing::subscriber::DefaultGuard;

    /// Initialize logging for tests with proper isolation using a guard
    /// Returns a guard that resets the subscriber when dropped
    fn init_logging_for_test(host_id: String) -> Result<DefaultGuard, Box<dyn std::error::Error>> {
        let level = match crate::config::LOG_LEVEL {
            "trace" => tracing::Level::TRACE,
            "debug" => tracing::Level::DEBUG,
            "info" => tracing::Level::INFO,
            "warn" => tracing::Level::WARN,
            "error" => tracing::Level::ERROR,
            _ => tracing::Level::INFO,
        };
        
        let filter = tracing_subscriber::filter::LevelFilter::from_level(level);
        
        // Create file-based layer (without host-id, includes LOG_CONTEXT)
        // Use a temp file for tests to avoid permission issues
        let test_log_path = format!("/tmp/guardian_test_{}.log", std::process::id());
        let file_layer = match FileLogLayer::new(test_log_path, crate::config::MAX_LOG_FILE_SIZE_MB) {
            Ok(layer) => Some(layer.with_filter(filter)),
            Err(e) => {
                eprintln!("Failed to initialize file logging in test: {}", e);
                None
            }
        };
        
        // Create OpenObserve layer if configured (with host-id)
        let oo_layer = crate::config::OPENOBSERVE_ENDPOINT.map(|endpoint| {
            OpenObserveLayer::new(
                endpoint,
                crate::config::OPENOBSERVE_ORG,
                crate::config::OPENOBSERVE_STREAM,
                crate::config::OPENOBSERVE_USER,
                crate::config::OPENOBSERVE_PASSWORD,
                host_id,
            )
        });
        
        // Create subscriber with available layers and set as default for this test
        let guard = match (file_layer, oo_layer) {
            (Some(file), Some(oo)) => {
                let subscriber = tracing_subscriber::registry().with(file).with(oo);
                tracing::subscriber::set_default(subscriber)
            }
            (Some(file), None) => {
                let subscriber = tracing_subscriber::registry().with(file);
                tracing::subscriber::set_default(subscriber)
            }
            (None, Some(oo)) => {
                let subscriber = tracing_subscriber::registry().with(oo);
                tracing::subscriber::set_default(subscriber)
            }
            (None, None) => {
                return Err("No logging layers available".into());
            }
        };
        
        tracing::info!("Test logging initialized");
        Ok(guard)
    }

    #[tokio::test]
    async fn test_logging_init() {
        let result = init_logging_for_test("127.0.0.1".to_string());
        assert!(result.is_ok());
        let _guard = result.unwrap();
        
        // Test that we can actually log
        tracing::info!("Test log message");
    }
    
    #[tokio::test]
    async fn test_log_context() {
        let _guard = init_logging_for_test("127.0.0.1".to_string())
            .expect("Failed to initialize logging for test");
        
        set_log_context("test-run".to_string(), Some("integration-001".to_string()));
        set_log_context("cluster-id".to_string(), Some("test-cluster".to_string()));
        
        tracing::info!("Test with context");
        tracing::info!(node_id = 12345, "Node initialized");
        
        // Context should appear in logs
        let ctx = get_log_context();
        assert_eq!(ctx.get("test-run"), Some(&"integration-001".to_string()));
        assert_eq!(ctx.get("cluster-id"), Some(&"test-cluster".to_string()));
    }
}
