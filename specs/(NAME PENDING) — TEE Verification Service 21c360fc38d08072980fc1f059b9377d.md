# (NAME PENDING) — TEE Verification Service

# Summary

The TEE Verification Service (TVS) is a distributed KBS backend for Confidential Containers, implementing a Byzantine fault-tolerant key management system running on AMD SEV-SNP VMs. The system provides hierarchical key derivation with exceptional disaster recovery properties and 99.999% availability requirements.

# System Architecture

### Remote Attestation Engine

**Purpose**: Validates SEV-SNP attestation quotes and manages trust establishment

**AMD SEV-SNP Integration**:

- **Quote Structure**: Full attestation report with launch measurement, TCB info, and chip ID
- **Certificate Chain Validation**: VCEK → ASK → ARK verification against AMD root certificates
- **Launch Measurement**: SHA-384 hash of exact VM memory state and vCPU configuration
- **TCB Version Enforcement**: Minimum firmware security levels (configurable per deployment)

### Hierarchical Key Manager

**Key Hierarchy**:

```
Root Key (Shamir 3-of-5, stored sealed)
├── Cluster Key (Shamir 3-of-5, weekly rotation)
    ├── Namespace Key (HKDF derived, daily rotation)
        ├── Volume Encryption Key (HKDF derived, on-demand)
        ├── Workload Signing Key (HKDF derived, on-demand)
        └── Application Secret Key (HKDF derived, on-demand)

```

**Cryptographic Specifications**:

- *Root Key Management*:
    - **Algorithm**: AES-256 key with Shamir Secret Sharing (3-of-5 threshold)
    - **Generation**: Hardware RNG (RDRAND/RDSEED) with entropy conditioning
    - **Storage**: Each shard sealed to `HMAC-SHA384(chip_id || launch_measurement || "root_shard")`
    - **Access Pattern**: ORAM-protected, constant-time operations only
    - **Reconstruction**: Requires live consensus from 3+ nodes, full audit logging
- *Cluster Key Derivation*:
    - **Algorithm**: `HKDF-SHA384(root_key, "cluster" || cluster_id || week_epoch, 32)`
    - **Distribution**: Shamir 3-of-5 sharing across active consensus nodes
    - **Rotation**: Weekly automatic, overlapping 48-hour transition period
    - **Sealing**: `AES-256-GCM(cluster_key_shard, chip_key || "cluster_shard" || shard_id)`
- *Namespace Key Derivation*:
    - **Algorithm**: `HKDF-SHA384(cluster_key, "namespace" || namespace_id || day_epoch, 32)`
    - **Caching**: In-memory only, maximum 24-hour lifetime
    - **Access Control**: Policy-based namespace isolation
- *Application Key Derivation*:
    - **Volume Keys**: `HKDF-SHA384(namespace_key, "volume" || volume_id || creation_timestamp, 32)`
    - **Workload Keys**: `HKDF-SHA384(namespace_key, "workload" || workload_id || pod_uid, 32)`
    - **Signing Keys**: `HKDF-SHA384(namespace_key, "signing" || workload_id || purpose, 32)`

### Node Heartbeat & Failure Detection System

**Heartbeat Protocol**:

- **Interval**: 10-second base interval with adaptive jitter (±2 seconds)
- **Transport**: Direct aTLS 1.3 connections between all node pairs (O(n²) topology)

**Failure Detection Logic**:

- **Miss Threshold**: 3 consecutive missed heartbeats = suspected failure
- **Confirmation Period**: 30-second grace period for transient issues
- **Network Partition Detection**: Asymmetric failure patterns indicate partitioning
- **Recovery Protocol**: Failed nodes must complete full re-attestation cycle

# Node Join Protocol & Pending Period

**Phase 1: Initial Attestation (30 seconds)**

1. New node generates SEV-SNP attestation quote
2. Submits quote + desired cluster credentials to any active node
3. Active nodes validate quote against policy (O(n-1) verification)
4. If valid, node enters network and recieves certificate

# State Consensus — Modified BFT-RAFT

**Overview**: Hybrid consensus combining RAFT leader election with Byzantine fault tolerance for critical operations.

**Consensus Domains**:

- **Operational Decisions**: Modified RAFT
    - Cluster key rotation
    - Certificate issuance
    - Heartbeat coordination

**BFT Operations Protocol**:

```
1. PREPARE: Leader proposes operation + attestation proof
2. PROMISE: Nodes validate proposal + sign acceptance
3. COMMIT: Leader broadcasts commit with 2f+1 signatures
4. APPLY: Nodes verify commit signatures + execute operation

```

**Leader Election Enhancement**:

- **Attestation Requirement**: Leader candidates must provide fresh SEV-SNP quote
- **Performance Weight**: Network latency and key derivation rate influence election
- **Byzantine Detection**: Invalid leaders detected via conflicting proposals

# Certificate Authority

**Root CA Configuration**:

ECDSA P-384 with 10-year root certificate lifetime.  Each node will get an Intermediate signing certificate that is sealed to disk using processor-specific keys w/ software boot measurements

**Node Certificate Properties**:

ECDSA P-384 with 30-day lifetimes.  Nodes will generate a P-384 key pair and CSR.  Node submits CSR and attestation quote.  TEE worker will validate attestation quote, proprose the certificate to the rest of the nodes via raft, then sign the certificate and commit the new certificate to the RAFT datastore.

# KBS Protocol Implementation

**Standard Endpoints**:

```
POST /kbs/v0/attest                    # Attestation initiation
GET  /kbs/v0/resource/{repo}/{type}/{tag} # Resource retrieval
GET  /kbs/v0/auth                      # Authentication status
POST /kbs/v0/key/{namespace}/{key_type} # Key derivation (custom)

```

**Request-Challenge-Attestation-Response (RCAR) Flow**:

1. TEE client submits a POST request to initiate an attestation
2. Node in Distributed Verification Service sends a challege
3. TEE client provides the hardware authenticity certificate chain, provides the software launch_measurement, and signs the challenge using the CPU-specific keys
4. Verify the certificates and measurements, then send the authorization data to the TEE client and gossip to the Distributed Verification Service to tell all nodes that Pod-X has valid hardware and software

## Deployment Architecture

The TEE Verification Service requires AMD EPYC Milan/Genoa processors with SEV-SNP support, 16GB RAM, 50GB replicated NVMe storage, and reliable low-latency networking. The software stack consists of a minimal Linux host, Firecracker hypervisor, a custom minimal read-only Linux guest OS, and a single statically-linked Rust binary that implements the entire service.

Why use a VM… Isn’t bare-metal a smaller trusted computing base (TCB) without having to worry about a malicious hypervisor interfering?

Well yes, a bare-metal deployment is a smaller TCB, but a malicious hypervisor really cant compromise the service.  A malicious hypervisor has the following capabilities:

- Load malicious software (Kernel or Firmware)
- DoS or Stop a VM

Hardware measures the firmware, kernel, and software that guest VM boots with.  If malicious software is inserted, this measurement will be impacted, and the node will be rejected since it has an unknown software configuration.  If the hypervisor starves the service for ram, or shuts off the process completely, then the node goes offline, and another can be spun-up to heal the network. Using the VMs simplifies the deployment and management significantly, while also making development, stress-testing, and failure drills much simpler & more straightforward.

# Disaster Recovery Procedures

As long as 3 VMs have working CPUs, and can access the encrypted disk with the secret shares, the system is fully recoverable.  It could also be possible to add in another layer of redundancy, where a set of VMs are brought online with the sole-purpose of being cold backups.  If the network detects these nodes coming online and its not a disaster scenario, then the disaster recovery nodes are kicked and shares are redistributed