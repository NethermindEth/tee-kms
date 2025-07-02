//! TDX attestation verification service binary.
//!
//! This binary provides a command-line interface for verifying TDX attestations.

use anyhow::Result;
use attestation::TdxAttestation;
use clap::{Parser, Subcommand};
use std::path::PathBuf;
use tracing::info;
use verification::{TdxVerifier, VerificationPolicy};

#[derive(Parser)]
#[command(name = "verification")]
#[command(about = "TDX attestation verification service")]
#[command(version)]
struct Cli {
    #[command(subcommand)]
    command: Commands,
    
    #[arg(short, long, help = "Enable verbose logging")]
    verbose: bool,
}

#[derive(Subcommand)]
enum Commands {
    /// Verify a TDX attestation from a JSON file
    Verify {
        #[arg(short, long, help = "Path to attestation JSON file")]
        attestation: PathBuf,
        
        #[arg(short, long, help = "Path to verification config JSON file")]
        config: Option<PathBuf>,
    },
    
    /// Generate a sample verification configuration
    GenerateConfig {
        #[arg(short, long, help = "Output path for config file")]
        output: PathBuf,
    },
}

#[tokio::main]
async fn main() -> Result<()> {
    let cli = Cli::parse();
    
    // Initialize logging
    let log_level = if cli.verbose { "debug" } else { "info" };
    tracing_subscriber::fmt()
        .with_env_filter(format!("verification={},attestation={}", log_level, log_level))
        .init();

    match cli.command {
        Commands::Verify { attestation, config } => {
            verify_attestation(attestation, config).await
        }
        Commands::GenerateConfig { output } => {
            generate_config(output).await
        }
    }
}

async fn verify_attestation(
    attestation_path: PathBuf,
    config_path: Option<PathBuf>,
) -> Result<()> {
    info!("Loading attestation from: {:?}", attestation_path);
    
    // Load attestation
    let attestation_json = std::fs::read_to_string(&attestation_path)?;
    let attestation: TdxAttestation = serde_json::from_str(&attestation_json)?;
    
    // Load or create verification config
    let config = match config_path {
        Some(path) => {
            info!("Loading verification config from: {:?}", path);
            let config_json = std::fs::read_to_string(&path)?;
            serde_json::from_str(&config_json)?
        }
        None => {
            info!("Using default verification config");
            VerificationPolicy::default()
        }
    };
    
    // Initialize verification service
    info!("Initializing verification service");
    let verifier = TdxVerifier::new(config).await?;
    
    // Perform verification
    info!("Starting attestation verification");
    let result = verifier.verify(&attestation).await?;
    
    // Output results
    println!("=== Verification Result ===");
    println!("Verified: {}", result.verified);
    
    if let Some(error) = &result.error {
        println!("Error: {}", error);
    }
    
    println!("TCB Status: {}", result.tcb_status);
    println!("Quote Verification: {}", result.quote_verification_result);
    println!("Collateral Expiration: {}", result.collateral_expiration_status);
    println!("Verified At: {}", result.verified_at);
    
    if !result.advisory_ids.is_empty() {
        println!("Advisory IDs: {:?}", result.advisory_ids);
    }
    
    // Output JSON for programmatic use
    println!("\n=== JSON Output ===");
    println!("{}", serde_json::to_string_pretty(&result)?);
    
    if !result.verified {
        std::process::exit(1);
    }
    
    Ok(())
}

async fn generate_config(output_path: PathBuf) -> Result<()> {
    info!("Generating verification config: {:?}", output_path);
    
    let config = VerificationPolicy::default();
    
    let config_json = serde_json::to_string_pretty(&config)?;
    std::fs::write(&output_path, config_json)?;
    
    println!("Configuration written to: {:?}", output_path);
    Ok(())
}