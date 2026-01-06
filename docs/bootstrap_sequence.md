# Bootstrap Sequence

Cluster formation protocol for Guardian nodes. Ensures secure, deterministic formation with split-brain prevention.

**Design rationale**: RAFT has no attestation logic. Attestation is isolated in `PeerAttestationManager`, network security in `Router`, cluster formation in `RaftCoordinator`. This keeps RAFT auditable.

## Cluster Formation State Machine

```mermaid
stateDiagram-v2
    [*] --> WaitForQuorum

    WaitForQuorum --> DiscoverCluster: trusted_peers >= 2

    DiscoverCluster --> WaitForMembership: cluster exists
    DiscoverCluster --> CheckMutualReadiness: no cluster

    CheckMutualReadiness --> CheckMutualReadiness: ready_set < 3
    CheckMutualReadiness --> Bootstrap: ready_set >= 3 AND lowest node_id
    CheckMutualReadiness --> WaitForBootstrap: ready_set >= 3 AND NOT lowest

    WaitForBootstrap --> WaitForMembership: cluster formed
    WaitForBootstrap --> CheckMutualReadiness: timeout (failover)
    WaitForBootstrap --> Bootstrap: became lowest ready node

    Bootstrap --> ClusterActive: initialized

    WaitForMembership --> ClusterActive: added by leader
    WaitForMembership --> [*]: timeout (error)

    ClusterActive --> ClusterActive: monitor + add new peers
```

### States

| State | Entry | Exit |
|-------|-------|------|
| **WaitForQuorum** | Startup | `trusted_count >= 2` |
| **DiscoverCluster** | Quorum reached | Query peer `/health`; branch on cluster existence |
| **CheckMutualReadiness** | No cluster found | Build ready set (mutual trust). If `>= 3` and lowest ID: bootstrap. Otherwise wait. |
| **Bootstrap** | Lowest ready node_id | Jitter delay, re-verify, call `initialize_cluster()` |
| **WaitForBootstrap** | Not lowest ready | Monitor peers; failover on 60s timeout |
| **WaitForMembership** | Cluster exists, not member | Leader adds us via `add_peer()`; 300s timeout |
| **ClusterActive** | Joined cluster | Leader monitors for new trusted peers |

## Mutual Readiness Protocol

Simple "lowest node_id bootstraps" fails when:
- Node with lowest ID is unreachable (deadlock)
- Node bootstraps before others are ready (premature 1-node cluster)

A node is "ready" when:
1. Has attested enough peers (`>= MIN_PEERS`)
2. Not in a cluster (`cluster_size == 0`)
3. Responds to health checks
4. **Trusts us** (mutual verification)

```mermaid
flowchart LR
    A[Query peer /health] --> B{ready_for_bootstrap?}
    B -->|no| X[Skip]
    B -->|yes| C{peer trusts us?}
    C -->|no| X
    C -->|yes| D[Add to ready_set]
```

Bootstrap triggers when `ready_set.len() >= 3` and `self.node_id == min(ready_set)`.

| Scenario | Outcome |
|----------|---------|
| Lowest ID node offline | Excluded from ready_set; next lowest bootstraps |
| Lowest ID starts late | ready_set forms without it; joins later |
| Asymmetric trust | Node excluded until mutual trust established |
| Network partition | Only partition with quorum (3+) can bootstrap |

## Bootstrap Phases

### Phase 1: Initialization (~1-2s)
1. Init logging, metrics
2. Detect public IP (DHCP option 224)
3. Compute `node_id` from IP
4. Load instance_id from tmpfs (generated at boot)
5. Compute measurement hash: `SHA256(RTMR0 || RTMR1 || RTMR2 || RTMR3)`
6. Init `TrustedPeerRegistry` and `GossipedPeerCache`
7. Start combined API server (`/health`, `/metrics`, `/guardian_node/*`)
8. **Generate gossip evidence**: TDX quote binding addresses to TEE instance
9. **Initial advertise**: POST self-advertisement (with evidence) to all registry nodes
10. Start `PeerAttestationManager` with wake-up channel
11. Start `PeerGossipManager`
12. Create `RaftNode`
13. Start `RaftCoordinator`


### Phase 2: Peer Discovery & Attestation

Two discovery sources, unified attestation path:

| Source | Mechanism | Latency |
|--------|-----------|---------|
| Measurement Registry | Periodic query (10s default) | 1-10s |
| Gossip Advertisement | Wake-up signal on `/guardian_node/advertise` | <1s |
| Attestation Request | Wake-up signal on `/guardian_node/attestation/:nonce` | <1s |

**Wake-up flow** (fast path for new nodes):

```
New Node (E)                          Existing Node (A)
    |                                       |
    |-- POST /guardian_node/advertise ----->|
    |   {evidence, addresses, instance_id}  | verify DCAP signature (~10ms)
    |                                       | verify address binding
    |                                       | add to gossip cache
    |                                       | wake_up_tx(E's IP)
    |                                       |
    |                       PeerAttestationManager wakes
    |<-- GET /guardian_node/attestation ----|
    |                                       |
    | generate TDX quote                    |
    | wake_up_tx(A's IP)                    |
    |--- attestation response ------------->|
    |                                       | verify quote + measurements
    |                                       | mark_trusted(E)
    |                                       |
    | PeerAttestationManager wakes          |
    |-- GET /guardian_node/attestation ---->|
    |                                       |
    |<-- attestation response --------------|
    | verify quote + measurements           |
    | mark_trusted(A)                       |
```

Result: mutual attestation in ~2 RTTs (<1 second typical).

**Deduplication**: Wake-up signals are deduplicated per-IP. If the same peer appears in both registry and gossip cache, only one attestation attempt occurs.

**`PeerAttestationManager` loop**:
```
select! {
    ip = wake_up_rx.recv() => try_attest_peer(ip)  // immediate
    _ = sleep(interval)    => attestation_cycle()  // periodic fallback
}
```

For each attestation attempt:
1. Check blacklist and backoff timer
2. `GET /guardian_node/attestation/{nonce}` with random 32-byte nonce
3. Verify TDX quote or SEV-SNP Report signature chain
4. Verify nonce binding in TdxQuote/SevReport Report-Data
6. Verify measurement hash against registry whitelist
7. Success: `mark_trusted(node_id)` with verified public key
8. Failure: exponential backoff (1s, 2s, 5s, 10s, 15s, 30s, 60s, 300s cap)

### Phase 3: Cluster Formation

See state machine above. `RaftCoordinator` handles discovery, mutual readiness checks, and bootstrap coordination.

### Phase 4: Steady State

**Leader**: heartbeats (500ms), log replication, monitors for new trusted peers, calls `add_peer()`.

**Followers**: receive heartbeats, replicate logs, start election on timeout (1.5-3s).

**All**: Router trust-gates RPC, `PeerAttestationManager` continues attestation, `PeerGossipManager` pulls peer lists every 5 minutes.

## Adding a Node to Existing Cluster

```mermaid
sequenceDiagram
    participant New as New Node
    participant Existing as Existing Node
    participant Registry

    New->>Registry: Query bootstrap nodes
    Registry-->>New: [Node IPs]
    New->>Existing: POST /guardian_node/advertise
    Note over Existing: Wake-up signal sent
    Existing->>New: GET /guardian_node/attestation/{nonce}
    New-->>Existing: TDX quote
    Note over Existing: mark_trusted(New)
    Note over New: Wake-up signal sent
    New->>Existing: GET /guardian_node/attestation/{nonce}
    Existing-->>New: TDX quote
    Note over New: mark_trusted(Existing)
    New->>Existing: GET /health
    Existing-->>New: cluster exists, size=N
    Note over New: Enter WAIT_FOR_MEMBERSHIP
    Note over Existing: Leader's RaftCoordinator detects new trusted peer
    Existing->>New: add_peer()
    Note over New: Become FOLLOWER
```

New node doesn't "request to join". Once mutually attested, the leader's `RaftCoordinator` adds it automatically.

## Guardian Node API

All peer-to-peer endpoints on port 8443:

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/guardian_node/attestation/:nonce` | GET | Generate TDX quote with nonce in report_data. Triggers wake-up if caller is unknown. |
| `/guardian_node/peers` | GET | Return known peer advertisements from gossip cache (max 50). |
| `/guardian_node/advertise` | POST | Receive TEE-authenticated peer advertisement. Verifies evidence, adds to cache, triggers wake-up. |

**Advertisement structure**:
```json
{
  "node_id": 3232266772,
  "raft_address": "192.168.122.20:8444",
  "api_address": "192.168.122.20:8443",
  "measurement_hash": "abc123...",
  "instance_id": "deadbeef...",
  "timestamp": 1704067200,
  "evidence": "<base64 TDX quote or SEV-SNP report>"
}
```

Each advertisement contains a TDX quote or SEV-SNP report that binds the advertised addresses to the TEE instance:

```
REPORTDATA (64 bytes):
┌────────────────────────────────────┬────────────────────────────────────┐
│ [0:32] Address Binding             │ [32:64] Instance ID | Zeroes       │
│ SHA256(raft_addr || api_addr)      │ Unique per-instance identifier     │
└────────────────────────────────────┴────────────────────────────────────┘
```

### Evidence Generation

At startup, each node generates gossip evidence once:

```rust
// In main.rs
let gossip_evidence = generate_gossip_evidence(&raft_address, &api_address, &instance_id).await?;

// Evidence contains:
// - REPORTDATA[0:32] = SHA256("192.168.1.10:8444" || "192.168.1.10:8443")
// - REPORTDATA[32:64] = instance_id if TDX 32 bytes of zeroes if SEV-SNP
```



## Security

### Trust Gate

```rust
// Router::send_rpc()
if !TrustedPeerRegistry::get().is_trusted(target).await {
    return Err(Unreachable("Peer not trusted"));
}
```

Untrusted peers cannot participate in RAFT (no heartbeats, elections, replication, or messages).

### Attestation Requirements

Peer added to `TrustedPeerRegistry` only after:
1. Valid TDX quote signature chain (Intel DCAP: AK certified by PCK, PCK certified by Intel Root CA)
2. Nonce binding in REPORTDATA (prevents replay)
3. Measurement hash (RTMRs) in registry whitelist
4. Public key hash in REPORTDATA (binds identity to attestation)

**Note**: TDX attestation fields (MRTD, RTMRs) are deterministic for identical software. Two TDX VMs with the same image have identical measurements. Per-instance uniqueness requires:
- **MR_CONFIG_ID**: VMM injects unique UUID at TD creation (recommended)
- **REPORTDATA**: Guest embeds ephemeral keypair hash at quote time

For SEV-SNP, firmware-generated REPORT_ID provides native instance uniqueness without VMM or guest intervention.

### Split-Brain Prevention

- Quorum: minimum 3 nodes to bootstrap
- Mutual trust: both sides must attest
- Deterministic: lowest `node_id` in ready set bootstraps
- Race prevention: jitter + re-verification

### Blacklisting

Invalid TDX signature, nonce mismatch, or malformed data triggers 24h blacklist.

## Failure Scenarios

| Scenario | Recovery |
|----------|----------|
| Bootstrap node crashes | Others timeout (60s), rebuild ready_set, next lowest bootstraps |
| Leader failure | Followers detect missing heartbeats (1.5-3s), elect new leader |
| Network partition | Only partition with quorum operates; others rejoin on heal |
| Late-starting node | Advertises to registry nodes, wake-up triggers fast mutual attestation, leader adds via `add_peer()` |
| Asymmetric trust | Node waits in ready_set check until mutual trust established |
| Wake-up channel full | Falls back to periodic attestation cycle (10s) |


## Health Endpoint

```json
{
  "node_id": 3232266772,
  "status": "BOOTSTRAPPING | LEARNER | FOLLOWER | CANDIDATE | LEADER",
  "term": 0,
  "cluster_size": 0,
  "trusted_peers": [3232266773, 3232266774]
}
```

| Field | Description |
|-------|-------------|
| `node_id` | Derived from IP |
| `status` | RAFT state or `BOOTSTRAPPING` |
| `term` | RAFT term (0 if bootstrapping) |
| `cluster_size` | Voter count |
| `trusted_peers` | Attested node_ids |
