//! TEE evidence generation for gossip advertisements.

use super::types::PeerAdvertisement;
use peer_registry::{is_tee_available, Tee};
use std::net::SocketAddr;
use tracing::{info, warn};

/// Generate TEE evidence for gossip advertisements.
///
/// Creates a TDX quote or SEV-SNP report with:
/// - REPORTDATA[0:32] = SHA256(raft_address || api_address)
/// - REPORTDATA[32:64] = instance_id
///
/// Returns empty string if no TEE is available (development mode).
pub async fn generate_gossip_evidence(
    raft_address: &SocketAddr,
    api_address: &SocketAddr,
    instance_id: &str,
) -> Result<String, String> {
    // Check if TEE is available
    let tee = if is_tee_available(Tee::Tdx) {
        Tee::Tdx
    } else if is_tee_available(Tee::Snp) {
        Tee::Snp
    } else {
        warn!("No TEE available - gossip will operate in non-TEE mode");
        return Ok(String::new());
    };

    // Compute address binding
    let binding = PeerAdvertisement::compute_address_binding(raft_address, api_address);

    // Decode instance_id
    let instance_bytes =
        hex::decode(instance_id).map_err(|e| format!("Invalid instance_id hex: {e}"))?;

    if instance_bytes.len() != 32 {
        return Err("Instance ID must be 32 bytes".to_string());
    }

    // Build REPORTDATA
    let mut report_data = [0u8; 64];
    report_data[0..32].copy_from_slice(&binding);
    report_data[32..64].copy_from_slice(&instance_bytes);

    info!(
        tee = ?tee,
        binding_prefix = hex::encode(&binding[0..8]),
        "Generating gossip evidence"
    );

    // Generate evidence based on TEE type
    match tee {
        Tee::Tdx => {
            use attester::{tdx::TdxAttester, Attester};

            let attester = TdxAttester::default();
            let evidence = attester
                .get_evidence(report_data.to_vec())
                .await
                .map_err(|e| format!("Failed to generate TDX evidence: {e}"))?;

            let json = serde_json::to_vec(&evidence)
                .map_err(|e| format!("Failed to serialize evidence: {e}"))?;

            Ok(base64::Engine::encode(&base64::engine::general_purpose::STANDARD, &json))
        }
        Tee::Snp => {
            use attester::{snp::SnpAttester, Attester};

            let attester = SnpAttester::default();
            let evidence = attester
                .get_evidence(report_data.to_vec())
                .await
                .map_err(|e| format!("Failed to generate SEV-SNP evidence: {e}"))?;

            let json = serde_json::to_vec(&evidence)
                .map_err(|e| format!("Failed to serialize evidence: {e}"))?;

            Ok(base64::Engine::encode(&base64::engine::general_purpose::STANDARD, &json))
        }
        _ => Err(format!("Unsupported TEE type: {tee:?}")),
    }
}
