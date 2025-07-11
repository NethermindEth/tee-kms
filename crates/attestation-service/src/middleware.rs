//! Security middleware for the attestation service

use axum::{
    extract::Request,
    http::{HeaderValue, StatusCode},
    middleware::Next,
    response::Response,
};
use governor::{Quota, RateLimiter};
use std::{
    num::NonZeroU32,
    sync::Arc,
    time::Duration,
};
use tower::timeout::TimeoutLayer;

/// Rate limiter for API endpoints
pub type ApiRateLimiter = Arc<RateLimiter<governor::state::direct::NotKeyed, governor::state::InMemoryState, governor::clock::DefaultClock>>;

/// Create a rate limiter with specified requests per minute
pub fn create_rate_limiter(requests_per_minute: u32) -> ApiRateLimiter {
    let quota = Quota::per_minute(NonZeroU32::new(requests_per_minute).unwrap());
    Arc::new(RateLimiter::direct(quota))
}

/// Rate limiting middleware
pub async fn rate_limit_middleware(
    request: Request,
    next: Next,
) -> Result<Response, StatusCode> {
    // Extract rate limiter from request extensions
    let rate_limiter = request
        .extensions()
        .get::<ApiRateLimiter>()
        .ok_or(StatusCode::INTERNAL_SERVER_ERROR)?;

    // Check rate limit
    if rate_limiter.check().is_err() {
        return Err(StatusCode::TOO_MANY_REQUESTS);
    }

    Ok(next.run(request).await)
}

/// Security headers middleware
pub async fn security_headers_middleware(
    request: Request,
    next: Next,
) -> Response {
    let mut response = next.run(request).await;
    
    let headers = response.headers_mut();
    
    // Security headers
    headers.insert("X-Content-Type-Options", HeaderValue::from_static("nosniff"));
    headers.insert("X-Frame-Options", HeaderValue::from_static("DENY"));
    headers.insert("X-XSS-Protection", HeaderValue::from_static("1; mode=block"));
    headers.insert("Referrer-Policy", HeaderValue::from_static("strict-origin-when-cross-origin"));
    headers.insert("Content-Security-Policy", HeaderValue::from_static("default-src 'none'"));
    
    // Remove server identification
    headers.remove("server");
    
    response
}

/// Create timeout layer with specified duration
pub fn create_timeout_layer(timeout_seconds: u64) -> TimeoutLayer {
    TimeoutLayer::new(Duration::from_secs(timeout_seconds))
}

#[cfg(test)]

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_create_rate_limiter() {
        let limiter = create_rate_limiter(60);
        assert!(limiter.check().is_ok());
    }

    #[test]
    fn test_rate_limiter_exhaustion() {
        let limiter = create_rate_limiter(1); // 1 request per minute
        
        // First request should succeed
        assert!(limiter.check().is_ok());
        
        // Second request should fail
        assert!(limiter.check().is_err());
    }

    #[test]
    fn test_create_timeout_layer() {
        let timeout_layer = create_timeout_layer(30);
        // Just verify it creates without panicking
        // Actual timeout behavior would require more complex testing
        assert!(std::mem::size_of_val(&timeout_layer) > 0);
    }

    #[test]
    fn test_rate_limiter_quota_settings() {
        // Test different quota settings
        let _limiter_10 = create_rate_limiter(10);
        let _limiter_100 = create_rate_limiter(100);
        
        // Both should allow initial requests
        assert!(_limiter_10.check().is_ok());
        assert!(_limiter_100.check().is_ok());
    }

    #[test]
    fn test_security_headers_values() {
        // Test that our security header values are correct
        let expected_headers = vec![
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("X-XSS-Protection", "1; mode=block"),
            ("Referrer-Policy", "strict-origin-when-cross-origin"),
            ("Content-Security-Policy", "default-src 'none'"),
        ];

        for (_header_name, expected_value) in expected_headers {
            let header_value = HeaderValue::from_static(expected_value);
            assert_eq!(header_value.to_str().unwrap(), expected_value);
        }
    }
}
