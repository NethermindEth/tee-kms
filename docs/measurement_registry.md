# Measurement Registry

## Overview

The Measurement Registry provides two critical functions for Guardian cluster operation:

1. **Measurement Verification**: Validate that a node's TDX measurements are trusted
2. **Node Discovery**: Provide initial bootstrap IP addresses for cluster formation

The registry is read-only from the perspective of Guardian nodes. Measurement approval and node registration are
administrative operations handled out-of-band.

## Core Concepts

### RTMR Measurements

TDX provides four Runtime Measurement Registers (RTMRs), each 48 bytes:

- **RTMR0**: Firmware (BIOS, bootloader, td-shim)
- **RTMR1**: OS kernel (kernel image, initramfs)
- **RTMR2**: Application (Guardian binary, configuration)
- **RTMR3**: Reserved

### Measurement Hash

A measurement hash uniquely identifies a software configuration:

```
measurement_hash = SHA-256(RTMR0 || RTMR1 || RTMR2 || RTMR3)
                 = 32 bytes
```

### Namespace

Each namespace has its own set of measurements.  The measurements for this guardian service are stored
in the `guardian` namespace.  External applications and services using the managed guardian identity/KMS will
each have their own namespace.  For example, the `nethermind-k8s-prod` namespace would be used for the
Nethermind confidential k8s cluster, and this namespace would have the trusted measurements for the Kata-Containers
VM with the k8s drivers.

```rust
struct TrustedMeasurement {
    namespace: String,
    rtmr0: [u8; 48],
    rtmr1: [u8; 48],
    rtmr2: [u8; 48],
    rtmr3: [u8; 48],
    revoked: bool,
}
```

### Ethereum-Backed Registry

**Contract Interface**:

```solidity
contract GuardianRegistry {
    struct Measurement {
        string namespace;
        bytes48 rtmr0;
        bytes48 rtmr1;
        bytes48 rtmr2;
        bytes48 rtmr3;
        bool revoked;
    }

    mapping(string => mapping(bytes32 => Measurement)) public measurements;

    function getMeasurement(
        string memory namespace,
        bytes32 measurementHash
    ) external view returns (Measurement memory);
}
```

**Rust Client**:

```rust
let contract_addr = "0x1234...5678";
let namespace = keccak256("guardian");
let measurement_hash = sha256(&[rtmr0, rtmr1, rtmr2, rtmr3].concat());

let measurement: TrustedMeasurement = ethereumRPC
    .provider
    .execute(contract_addr.getMeasurement("guardian", measurement_hash))
    .await?
    .into();

if measurement.revoked {
    return Err("Measurement revoked");
}
```

### HTTP Measurement Registry

**API**:

```
GET /measurements/{namespace}/{measurement_hash}

Response (200):
{
  "namespace": "guardian",
  "rtmr0": "hex_96_chars",
  "rtmr1": "hex_96_chars",
  "rtmr2": "hex_96_chars",
  "rtmr3": "hex_96_chars",
  "revoked": false
}

Response (404):
{
  "error": "Measurement not found"
}
```

**Rust Client**:

```rust
let url = format!(
    "{}/measurements/{}/{}",
    registry_url,
    namespace,
    hex::encode(measurement_hash)
);

let measurement: TrustedMeasurement = reqwest::get(&url)
    .await?
    .json()
    .await?
    .into();

if measurement.revoked {
    return Err("Measurement revoked");
}
```


## Node Discovery Protocol

Provides initial bootstrap IPs for cluster formation. Nodes use these IPs to discover the cluster, then use peer exchange (PEX) for ongoing discovery.

### Data Structure

```rust
struct BootstrapNode {
    ip_address: IpAddr,
    raft_port: u16,
    api_port: u16,
}
```

### Ethereum-Backed Registry

**Contract Interface**:

```solidity
contract GuardianRegistry {
    struct NodeEndpoint {
        uint32 ipAddress;  // 4 bytes (IPv4)
        uint16 raftPort;
        uint16 apiPort;
    }

    NodeEndpoint[] public nodeEndpoints;

    function getNodes() external view returns (NodeEndpoint[] memory);
}
```

### HTTP Measurement Registry

**API**:

```
GET /nodes

Response (200):
{
  "nodes": [
    {
      "ip_address": "192.168.100.10",
      "raft_port": 8444,
      "api_port": 8443
    },
    {
      "ip_address": "192.168.100.11",
      "raft_port": 8444,
      "api_port": 8443
    }
  ]
}
```


## Bootstrap Flow

### 1. Node Startup

```rust
// Generate attestation
let attestation = TdxAttestation::generate(&[0u8; 64])?;

// Compute measurement hash
let measurement_hash = sha256(&[
    attestation.rtmr_state.rtmr0,
    attestation.rtmr_state.rtmr1,
    attestation.rtmr_state.rtmr2,
    attestation.rtmr_state.rtmr3,
].concat());
```

### 2. Verify Measurement

```rust
// Query registry
let measurement = registry.get_measurement(namespace, measurement_hash).await?;

if measurement.revoked {
    panic!("Measurement revoked, cannot join cluster");
}

// Measurement approved, proceed
```

### 3. Discover Bootstrap Nodes

```rust
// Get initial node list
let bootstrap_nodes = registry.get_nodes(namespace).await?;

if bootstrap_nodes.is_empty() {
    // First node in cluster
    raft.initialize({self}).await?;
} else {
    // Join existing cluster
    for node in bootstrap_nodes {
        router.add_node(node.ip_address, node.raft_port).await;
    }

    // Standard RAFT join with attestation
    let leader = discover_leader(&router).await?;
    raft.join_cluster(leader).await?;
}
```

### 4. Ongoing Discovery

After bootstrap, nodes use peer exchange (PEX) for discovery:

```rust
// Every 30 seconds, ask random peer for their peer list
let peers = router.pex_request(random_peer).await?;

// Add new peers discovered via PEX
for peer in peers {
    router.add_node(peer.id, peer.address).await;
}
```

**Note**: Registry is only used for initial bootstrap. PEX handles ongoing peer discovery.

## Configuration

### Ethereum Registry

```bash
export MEASUREMENT_REGISTRY_TYPE=ethereum
export MEASUREMENT_REGISTRY_CONTRACT=0x1234567890abcdef...
export ETH_RPC_URL=https://mainnet.infura.io/v3/YOUR_KEY
export MEASUREMENT_NAMESPACE=guardian-mainnet
```

### HTTP Registry

```bash
export MEASUREMENT_REGISTRY_TYPE=http
export MEASUREMENT_REGISTRY_URL=http://registry.example.com:9000
export MEASUREMENT_NAMESPACE=guardian-mainnet
```

## Security Model

### Measurement Verification

**Threat**: Unauthorized node joins cluster

**Mitigation**: Node must have measurement hash in registry. Registry is controlled by admin multi-sig.

**Attack Surface**:
- Ethereum: Byzantine fault tolerant, requires admin key compromise
- HTTP: Requires registry compromise or MITM

### Node Discovery

**Threat**: Malicious node in bootstrap list

**Attack**: Attacker adds their IP to registry

**Mitigation**: Bootstrap IPs are just initial contacts. Nodes must still pass attestation verification during RAFT join. Even if bootstrap node is malicious, it cannot join cluster without approved measurement.

**Trust Model**:
- Registry provides initial IPs (unverified)
- Nodes verify each other via attestation during RAFT join
- Malicious bootstrap node can only DoS discovery, not compromise cluster

## Administrative Operations

Node operators do not perform these operations. These are performed by cluster administrators out-of-band.

### Approve Measurement

**Purpose**: Allow nodes with this measurement to join

**Ethereum**:
```solidity
// Multi-sig transaction
registry.approveMeasurement(
    namespace,
    rtmr0,
    rtmr1,
    rtmr2,
    rtmr3
);
```

**HTTP**:
```bash
# Admin adds to registry database
redis-cli HSET measurements:guardian-mainnet:0xabc123... \
  rtmr0 "..." \
  rtmr1 "..." \
  rtmr2 "..." \
  rtmr3 "..." \
  approved_at "1705334400" \
  revoked "false"
```

### Revoke Measurement

**Purpose**: Remove compromised measurement from cluster

**Ethereum**:
```solidity
// Multi-sig transaction
registry.revokeMeasurement(namespace, measurementHash);
```

**HTTP**:
```bash
# Admin updates registry
redis-cli HSET measurements:guardian-mainnet:0xabc123... revoked "true"
```

**Effect**: Nodes query registry every 5 minutes. Within 5 minutes, all nodes with revoked measurement are excluded from discovery.

### Add Bootstrap Node

**Purpose**: Add IP to bootstrap list

**Ethereum**:
```solidity
registry.addNode(namespace, ipAddress, raftPort, apiPort);
```

**HTTP**:
```bash
redis-cli RPUSH nodes:guardian-mainnet \
  '{"ip_address":"192.168.100.10","raft_port":8444,"api_port":8443}'
```

### Remove Bootstrap Node

**Ethereum**:
```solidity
registry.removeNode(namespace, index);
```

**HTTP**:
```bash
redis-cli LREM nodes:guardian-mainnet 1 \
  '{"ip_address":"192.168.100.10","raft_port":8444,"api_port":8443}'
```

## Implementation Notes

### Measurement Hash Computation

```rust
use sha2::{Sha256, Digest};

fn compute_measurement_hash(rtmr_state: &RtmrState) -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(&rtmr_state.rtmr0);
    hasher.update(&rtmr_state.rtmr1);
    hasher.update(&rtmr_state.rtmr2);
    hasher.update(&rtmr_state.rtmr3);
    hasher.finalize().into()
}
```

### Registry Query Interval

Nodes query the registry every 5 minutes to detect revocations:

```rust
loop {
    tokio::time::sleep(Duration::from_secs(300)).await;

    // Re-verify our measurement
    let measurement = registry.get_measurement(namespace, our_hash).await?;
    if measurement.revoked {
        panic!("Our measurement was revoked, exiting");
    }

    // Discover new bootstrap nodes
    let nodes = registry.get_nodes(namespace).await?;
    for node in nodes {
        router.try_add_node(node).await;
    }
}
```

### Error Handling

If registry is unavailable:
- Measurement verification: Node cannot start (fail closed)
- Node discovery: Node uses cached bootstrap IPs + PEX (degrade gracefully)

```rust
match registry.get_measurement(namespace, hash).await {
    Ok(m) if !m.revoked => { /* proceed */ }
    Ok(m) if m.revoked => panic!("Measurement revoked"),
    Err(e) => panic!("Cannot verify measurement: {}", e),
}

match registry.get_nodes(namespace).await {
    Ok(nodes) => bootstrap_from(nodes).await,
    Err(e) => {
        warn!("Registry unavailable: {}", e);
        bootstrap_from_cache().await  // Use last known good state
    }
}
```

## FAQ

**Q: What happens if registry goes offline?**

A: New nodes cannot verify measurements and will not start. Existing nodes continue operating until the 24 hour
attestation validity expires and nodes re-verify their peers

**Q: How often do nodes query the registry?**

A: Every 5 minutes for measurement verification and node discovery updates.  If a measurment is revoked,
it can take a max of 5 minutes for the nodes to detect the revoked measurement and drop any peers
with invalid attestations.

**Q: How are measurements extracted from VMs?**

A: Boot VM in TDX mode, SSH in, run `/bin/tdx-info` which reads RTMRs from `/dev/tdx_guest`.

**Q: What if two nodes have the same measurement?**

A: Normal. Measurement identifies software configuration, not node identity. Multiple nodes can run the same build.
