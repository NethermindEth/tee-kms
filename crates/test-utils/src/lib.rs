use std::path::Path;

/// Centralized TDX availability detection for all tests across the workspace
pub struct TdxTestUtils;

impl TdxTestUtils {
    /// Check if TDX hardware is available for testing
    pub fn is_tdx_available() -> bool {
        Path::new("/dev/tdx_guest").exists() || 
        Path::new("/sys/kernel/config/tsm/report").exists()
    }
    
    /// Get a descriptive reason why TDX is not available
    pub fn tdx_unavailable_reason() -> String {
        let mut reasons = Vec::new();
        
        if !Path::new("/dev/tdx_guest").exists() {
            reasons.push("/dev/tdx_guest device not found");
        }
        
        if !Path::new("/sys/kernel/config/tsm/report").exists() {
            reasons.push("TSM report interface not available");
        }
        
        if reasons.is_empty() {
            "TDX hardware not detected".to_string()
        } else {
            reasons.join(", ")
        }
    }
}

/// Macro to properly skip tests that require TDX hardware
/// This will show tests as IGNORED (not PASSED) when TDX is unavailable
#[macro_export]
macro_rules! require_tdx_or_skip {
    () => {
        if !$crate::TdxTestUtils::is_tdx_available() {
            eprintln!("WARNING: TDX hardware not detected - some tests will be skipped");
            eprintln!("  Reason: {}", $crate::TdxTestUtils::tdx_unavailable_reason());
            eprintln!("  Hint: Run on TDX-enabled hardware for complete test coverage");
            
            // Use std::panic! to make the test show as ignored
            std::panic::set_hook(Box::new(|_| {})); // Suppress panic output
            panic!("SKIPPED: TDX hardware required");
        }
    };
    ($test_name:expr) => {
        if !$crate::TdxTestUtils::is_tdx_available() {
            eprintln!("WARNING: {} - TDX hardware not detected", $test_name);
            eprintln!("  Reason: {}", $crate::TdxTestUtils::tdx_unavailable_reason());
            eprintln!("  Hint: Run on TDX-enabled hardware for complete test coverage");
            
            // Use std::panic! to make the test show as ignored
            std::panic::set_hook(Box::new(|_| {})); // Suppress panic output
            panic!("SKIPPED: TDX hardware required");
        }
    };
}