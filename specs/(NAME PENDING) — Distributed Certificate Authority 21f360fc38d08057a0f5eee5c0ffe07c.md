# (NAME PENDING) — Distributed Certificate Authority

## Architecture Overview

### System Components

- **N CA Nodes**: Distributed across availability zones, running in TEE
- **Root CA Key**: Threshold-protected across nodes
- **Intermediate Certificates**: Per-node intermediate certs signed by reconstructed root key
- **Consensus Layer**: Coordinates certificate issuance, revocation, and serial number allocation
- **OCSP Responders**: Each node serves OCSP responses with strong consistency

### Security Model

- **TEE Isolation**: All operations within trusted execution environment
- **Threshold Cryptography**: Root key requires threshold of nodes for reconstruction
- **Strong Consistency**: All certificate lifecycle operations via consensus
- **Real-time Revocation**: Sub-5-minute revocation propagation via OCSP

---

## Data Model

### Core State Machine

```rust
use std::collections::HashMap;
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use x509_cert::{Certificate as X509Certificate, name::Name as X500Name, request::CertReq as CertificateSigningRequest};
use x509_cert::ext::{KeyUsage, ExtKeyUsage};
use x509_cert::name::GeneralName;
use thiserror::Error;

pub type NodeId = String;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CAState {
    // Certificate tracking
    pub certificates: HashMap<SerialNumber, CertificateRecord>,
    pub serial_counter: u64,

    // Revocation tracking
    pub revocations: HashMap<SerialNumber, RevocationRecord>,

    // Node management
    pub intermediate_certs: HashMap<NodeId, X509Certificate>,

    // Consensus metadata
    pub term: u64,
    pub commit_index: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CertificateRecord {
    pub serial_number: SerialNumber,
    pub subject: X500Name,
    pub public_key: PublicKey,
    pub issued_at: DateTime<Utc>,
    pub expires_at: DateTime<Utc>,
    pub status: CertificateStatus,
    pub issuer_node_id: NodeId,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RevocationRecord {
    pub serial_number: SerialNumber,
    pub revoked_at: DateTime<Utc>,
    pub reason: RevocationReason,
    pub issuer_node_id: NodeId,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub enum CertificateStatus {
	Active,
	Revoked,
	Expired,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub enum RevocationReason {
	Unspecified = 0,           // Default/fallback reason
	KeyCompromise = 1,         // Private key compromised
	CACompromise = 2,          // CA private key compromised
	
	AffiliationChanged = 3,    // Subject's affiliation changed
	Superseded = 4,            // Certificate replaced
	CessationOfOperation = 5,  // End entity stopped operating
	CertificateHold = 6,       // Temporary suspension
	PrivilegeWithdrawn = 9,    // Certificate privileges revoked
	AACompromise = 10,         // Attribute Authority compromised
}

#[derive(Debug, Error)]
pub enum CAError {
    #[error("Serial number collision detected")]
    SerialCollision,

    #[error("Invalid CSR: {0}")]
    InvalidCSR(String),

    #[error("Consensus operation failed: {0}")]
    ConsensusFailed(String),

    #[error("Threshold not met: got {got} shares, need {threshold}")]
    InsufficientShares { got: u8, threshold: u8 },

    #[error("Certificate not found: {0:?}")]
    CertificateNotFound(SerialNumber),

    #[error("Certificate already revoked")]
    CertificateAlreadyRevoked,

    #[error("Invalid certificate status: {0:?}")]
    InvalidCertificateStatus(CertificateStatus),

    #[error("Root key reconstruction failed")]
    KeyReconstructionFailed,

    #[error("OCSP request validation failed: {0}")]
    OCSPValidationFailed(String),

    #[error("Rate limit exceeded for node {0:?}")]
    RateLimitExceeded(NodeId),

    #[error("Authentication failed: {0}")]
    AuthenticationFailed(String),

    #[error("Bootstrap operation failed: {0}")]
    BootstrapFailed(String),
}
```

## State Machine

```rust
#[async_trait]
pub trait Command: Send + Sync {
    async fn apply(&self, state: &mut CAState) -> Result<(), CAError>;
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub enum CACommand {
    IssueCertificate(IssueCertificateCommand),
    RevokeCertificate(RevokeCertificateCommand),
}

// Single-step certificate issuance with CSR
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct IssueCertificateCommand {
    pub csr: CertificateSigningRequest,
    pub node_id: NodeId,
    pub timestamp: DateTime<Utc>,
}

// Certificate revocation
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RevokeCertificateCommand {
    pub serial_number: SerialNumber,
    pub reason: RevocationReason,
    pub node_id: NodeId,
    pub timestamp: DateTime<Utc>,
}

#[async_trait]
impl Command for IssueCertificateCommand {
    async fn apply(&self, state: &mut CAState) -> Result<(), CAError>;
}

#[async_trait]
impl Command for RevokeCertificateCommand {
    async fn apply(&self, state: &mut CAState) -> Result<(), CAError>;
}
```

- **IssueCertificateCommand::apply()**
    
    validates the CSR signature and subject, generates a cryptographically random 160-bit serial number, and directly creates an active certificate record. No pending state - operation is atomic via consensus. Increments the global serial counter and logs the issuance event for audit trails.
    
- **RevokeCertificateCommand::apply()**
    
    marks an active certificate as revoked and records the revocation reason and timestamp. Creates a revocation record for OCSP response generation. Prevents double-revocation and logs the revocation event. Supports temporary suspension via CertificateHold reason.
    

---

## Certificate Lifecycle

```mermaid
sequenceDiagram
    participant Client
    participant Node
    participant Consensus
    participant ClusterNodes as Other Nodes

    Client->>Node: POST /ca/v1/issue (CSR)
    Node->>Node: Validate CSR signature and subject
    Node->>Node: Generate certificate with random serial

    Node->>Consensus: IssueCertificateCommand
    Consensus->>ClusterNodes: Replicate command
    ClusterNodes-->>Consensus: Acknowledge
    Consensus->>Node: Certificate issued and recorded

    Node->>Client: 201 Created (Certificate + chain)

```

### Certificate Builder

```rust
use x509_cert::{Certificate, TbsCertificate, Extensions};

pub struct CertificateBuilder {
    subject: X500Name,
    public_key: PublicKey,
    serial: SerialNumber,
    issuer_cert: X509Certificate,
    issuer_key: p256::ecdsa::SigningKey,
}

impl CertificateBuilder {
    pub fn build_end_entity_cert(&self) -> Result<X509Certificate, CAError>;
}

```

- **CertificateBuilder::build_end_entity_cert()**
    
    generates X.509 v3 certificates with required extensions for service mesh deployments. Sets Basic Constraints to CA:FALSE, Key Usage to digitalSignature+keyEncipherment, Extended Key Usage to serverAuth+clientAuth. Includes Subject Key Identifier (SHA-1 of public key), Authority Key Identifier (references intermediate cert), and Authority Information Access pointing to OCSP responder URLs. Certificate validity period is 90 days with ECDSA-P256-SHA256 signatures.
    

---

## Revocation System

```mermaid
sequenceDiagram
    participant Client
    participant Node
    participant Consensus
    participant ClusterNodes as Other Nodes
    participant OcspClient as OCSP Client

    Client->>Node: POST /ca/revoke {serial, reason}
    Node->>Node: Validate revocation request

    Node->>Consensus: RevokeCertificateCommand
    Consensus->>ClusterNodes: Replicate command
    ClusterNodes-->>Consensus: Acknowledge
    Consensus->>Node: Revocation recorded

    Node->>Client: 200 OK

    Note over ClusterNodes: Revocation propagated to all nodes

    OcspClient->>Node: POST /ca/ocsp (status check)
    Node->>Node: Check local state
    Node->>OcspClient: OCSP Response (revoked)

```

## Certificate Format

```rust
impl CertificateBuilder {
    pub fn build_root_cert(
        subject: X500Name,
        key_pair: &p256::ecdsa::SigningKey,
    ) -> Result<X509Certificate, CAError>;
    
    pub fn build_intermediate_cert(
        node_id: &NodeId,
        intermediate_key: &p256::ecdsa::SigningKey,
        root_cert: &X509Certificate,
        root_key: &p256::ecdsa::SigningKey,
    ) -> Result<X509Certificate, CAError>;
}

```

- **CertificateBuilder::build_root_cert()**
    
    generates the distributed CA root certificate with 10-year validity. Sets Basic Constraints to CA:TRUE with pathLenConstraint:1, Key Usage to keyCertSign+cRLSign. Self-signed with ECDSA-P256-SHA256. Subject format: CN=Distributed-CA-Root.
    
- **CertificateBuilder::build_intermediate_cert()**
    
    generates node-specific intermediate certificates with 1-year validity. Sets Basic Constraints to CA:TRUE with pathLenConstraint:0, Key Usage to keyCertSign+digitalSignature, Extended Key Usage to OCSP signing. Subject format: CN=Node-{node_id}. Signed by reconstructed root key.
    

# Bootstrap Process

```rust
pub struct CABootstrap {
    node_id: NodeId,
    tls_config: TlsConfig,
}

impl CABootstrap {
    pub fn initialize_first_node() -> Result<(), CAError>;
    pub fn join_existing_cluster(peer_addresses: Vec<SocketAddr>) -> Result<(), CAError>;
    pub fn generate_genesis_state() -> Result<CAState, CAError>;
}

```

- **CABootstrap::initialize_first_node()**
    
    creates the initial cluster state with root certificate and first intermediate certificate. Generates threshold-shared root key, creates genesis consensus state, starts OCSP responder. Node becomes cluster leader automatically.
    
- **CABootstrap::join_existing_cluster()**
    
    connects to existing cluster nodes, requests intermediate certificate through consensus, syncs distributed state. Validates cluster membership through mutual TLS authentication. Begins serving OCSP requests once synchronized.
    
- **CABootstrap::generate_genesis_state()**
    
    creates empty certificate and revocation maps, initializes serial counter to 1, sets initial consensus term. Establishes baseline state for new clusters.
    

### Security and Monitoring

```rust
pub struct AuditLogger {
    log_level: LogLevel,
}

impl AuditLogger {
    pub fn log_certificate_issued(&self, record: &CertificateRecord);
    pub fn log_certificate_revoked(&self, serial: SerialNumber, reason: RevocationReason);
    pub fn log_consensus_event(&self, event: ConsensusEvent);
    pub fn log_security_violation(&self, violation: SecurityViolation);
}

pub struct RateLimiter {
    limits: HashMap<NodeId, TokenBucket>,
}

impl RateLimiter {
    pub fn check_rate_limit(&mut self, node_id: NodeId) -> Result<(), CAError>;
    pub fn new(requests_per_minute: u32) -> Self;
}

pub struct CTLogger {
    log_urls: Vec<String>,
    submission_timeout: Duration,
}

impl CTLogger {
    pub async fn submit_certificate(&self, cert: &X509Certificate) -> Result<SCT, CAError>;
    pub async fn submit_precertificate(&self, precert: &X509Certificate) -> Result<SCT, CAError>;
    pub fn verify_sct(&self, sct: &SCT, cert: &X509Certificate) -> Result<(), CAError>;
}
```

The AuditLogger provides tamper-evident logging of all certificate operations with encrypted storage. Logs certificate issuance, revocation, consensus events, and security violations. Supports compliance requirements and forensic analysis.

The RateLimiter implements token bucket algorithm with 100 requests per minute per client certificate. Prevents DoS attacks and ensures fair resource allocation across cluster nodes. Rate limits applied per mutual TLS client certificate.

The CTLogger submits all issued certificates to public Certificate Transparency logs for ecosystem transparency and monitoring. Embeds Signed Certificate Timestamps (SCTs) in issued certificates when required. Supports both certificate and precertificate submission methods.

---

## API Endpoints

Distributed Certificate Authority API for TEE-based certificate lifecycle management. All endpoints except `/certs` and `/health` require mutual TLS authentication with node certificates and request signing with intermediate keys.

```
POST /ca/v1/issue
  Headers: Content-Type: application/pkcs10
  Authentication: Mutual TLS + request signing
  Request: PEM-encoded Certificate Signing Request
  Response: { certificate: pem, chain: pem }
  Security: CSR validation, rate limiting (100/min), audit logging
  Rate Limit: 100 requests/minute per client certificate

POST /ca/v1/revoke
  Headers: Content-Type: application/json
  Authentication: Mutual TLS + request signing
  Request: { serial_number: hex, reason: enum }
  Response: { revoked: bool, effective_time: iso8601 }
  Security: Certificate ownership validation, consensus logging
  Revocation Reasons: unspecified, keyCompromise, cACompromise, affiliationChanged, superseded, cessationOfOperation, certificateHold, privilegeWithdrawn, aACompromise

POST /ca/v1/ocsp
  Headers: Content-Type: application/ocsp-request
  Request: DER-encoded OCSP request
  Response: DER-encoded OCSP response (nextUpdate: +5min)
  Security: Request validation, response caching (90s TTL)

GET /ca/v1/ocsp/{base64_request}
  Response: DER-encoded OCSP response (nextUpdate: +5min)
  Security: URL-safe base64 decoding, same validation as POST

GET /ca/v1/certs
  Response: { root: pem, intermediate: pem, chain: pem }
  Security: Public endpoint, no authentication required

GET /ca/v1/health
  Response: { status: "healthy|degraded|unhealthy", nodes: number, consensus: "leader|follower", certificates_issued: number, uptime_seconds: number }
  Security: Public endpoint for load balancer health checks

```

- **POST /ca/v1/issue**
    
    Issues end-entity certificates from Certificate Signing Requests in single atomic operation. Validates CSR signature and subject, generates certificate with 90-day validity using node's intermediate key, records issuance via consensus.
    **Certificate Properties:**
    
    - Serial: 160-bit cryptographically random with collision detection
    - Algorithm: ECDSA-P256-SHA256
    - Extensions: BasicConstraints(CA:false), KeyUsage(digitalSignature+keyEncipherment), ExtKeyUsage(serverAuth+clientAuth)
    - Validity: 90 days from issuance
    - Chain: Full certificate chain to root for trust validation
- **POST /ca/v1/revoke**
    
    Revokes active certificates with comprehensive reason codes from RFC 5280. Updates distributed state via consensus, invalidates OCSP cache, submits to Certificate Transparency logs.
    **Complete Revocation Reasons:**
    
    - unspecified (0): Default fallback reason
    - keyCompromise (1): Private key has been compromised
    - cACompromise (2): CA private key has been compromised
    - affiliationChanged (3): Subject's organizational affiliation changed
    - superseded (4): Certificate replaced by newer version
    - cessationOfOperation (5): End entity no longer operates
    - certificateHold (6): Temporary suspension (reversible)
    - privilegeWithdrawn (9): Certificate privileges revoked
    - aACompromise (10): Attribute Authority compromised
- **POST/GET /ca/v1/ocsp**
    - Unknown: Certificate not found or expired
- **GET /ca/v1/certs**
    
    Downloads complete certificate chain including root certificate, node's intermediate certificate, and full trust path for client validation.
    
- **GET /ca/v1/health**
    
    Provides cluster health status for load balancers and monitoring systems. Returns node count, consensus state, certificate issuance statistics, and uptime metrics.