//! API route definitions

use axum::{
    middleware,
    routing::{get, post},
    Router,
};
use tower_http::{
    cors::CorsLayer,
    trace::TraceLayer,
};

use crate::{
    handlers::{AppState, generate_attestation_handler, health_handler, info_handler, verify_attestation_handler},
    middleware::{create_rate_limiter, rate_limit_middleware, security_headers_middleware},
};

/// Create the main API router
pub fn create_router(state: AppState) -> Router {
    // Create rate limiter (60 requests per minute)
    let rate_limiter = create_rate_limiter(60);
    
    Router::new()
        // Health and info endpoints (no rate limiting)
        .route("/health", get(health_handler))
        .route("/info", get(info_handler))
        
        // Attestation endpoints (with rate limiting)
        .route("/v1/attestation/generate", post(generate_attestation_handler))
        .route("/v1/attestation/verify", post(verify_attestation_handler))
        .layer(middleware::from_fn(rate_limit_middleware))
        .layer(axum::Extension(rate_limiter))
        
        // Security middleware
        .layer(middleware::from_fn(security_headers_middleware))
        
        // CORS (restrictive by default)
        .layer(
            CorsLayer::new()
                .allow_methods([axum::http::Method::GET, axum::http::Method::POST])
                .allow_headers([axum::http::header::CONTENT_TYPE])
        )
        
        // Request tracing
        .layer(TraceLayer::new_for_http())
        
        // Application state
        .with_state(state)
}