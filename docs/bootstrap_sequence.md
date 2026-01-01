# Bootstrap Sequence

This document describes the cluster formation protocol for Guardian nodes. The protocol ensures secure, deterministic cluster formation with split-brain prevention.

## Architecture Overview

The consensus module implements a clean separation between attestation and RAFT:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          Attestation Layer                                   │
│                                                                              │
│  PeerAttestationManager                                                      │
│  ├── Discovers peers via measurement registry + gossip                      │
│  ├── Performs TDX attestation verification (verify_and_trust_peer)          │
│  ├── Populates TrustedPeerRegistry on success                               │
│  └── Triggers RaftNode.add_peer() when we're the leader                     │
│                                                                              │
└──────────────────────────────┬──────────────────────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         TrustedPeerRegistry                                  │
│                                                                              │
│  - Set of node IDs that have passed attestation                             │
│  - Shared between PeerAttestationManager, Router, and RaftCoordinator       │
│  - Not persisted - rebuilt on each boot via mutual attestation              │
│                                                                              │
└──────────────────────────────┬──────────────────────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                              Router                                          │
│                                                                              │
│  - Checks TrustedPeerRegistry before each outbound RPC                      │
│  - Untrusted peers: returns Unreachable error                               │
│  - OpenRaft handles Unreachable automatically (retries, elections, etc.)    │
│                                                                              │
└──────────────────────────────┬──────────────────────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                            RaftNode                                          │
│                                                                              │
│  - Pure RAFT consensus via OpenRaft                                         │
│  - No attestation logic - completely agnostic                               │
│  - Sees untrusted peers as "unreachable"                                    │
│                                                                              │
└─────────────────────────────────────────────────────────────────────────────┘
```

## Why This Separation?

**Previous model**: Nodes sent `JoinRequest` with attestation to the leader, who verified and added them.

**Problems**:
- RAFT layer coupled to attestation logic
- Complex nonce management in RAFT module
- Leader had to verify attestations (security-critical code in RAFT)

**New model**: RAFT doesn't know about attestation at all.

**Benefits**:
- RAFT code is simpler and easier to audit
- Attestation logic is isolated in `PeerAttestationManager`
- Network-level security via `Router` prevents any RPC to untrusted peers
- OpenRaft's existing "unreachable peer" handling works automatically

## Bootstrap Phases

### Phase 1: Service Initialization

```
┌─────────────────────────────────────────────────────────────────┐
│                     Node Startup                                 │
│                                                                  │
│  1. Initialize logging, metrics, Loki                           │
│  2. Detect public IP (DHCP option 224)                          │
│  3. Compute node_id from IP address                             │
│  4. Load/generate node keypair                                  │
│  5. Generate TDX attestation (if available)                     │
│  6. Compute measurement hash (SHA256 of RTMRs)                  │
│  7. Create empty TrustedPeerRegistry                            │
│  8. Start API servers (in bootstrapping mode)                   │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

Duration: ~1-2 seconds

### Phase 2: Peer Discovery and Attestation

```
┌─────────────────────────────────────────────────────────────────┐
│                 PeerAttestationManager Loop                      │
│                                                                  │
│  ┌─────────────────────────────────────────────────────────┐    │
│  │ 1. Query measurement registry for bootstrap nodes       │    │
│  │ 2. Merge with gossip cache (if enabled)                 │    │
│  │ 3. For each peer not yet trusted:                       │    │
│  │    a. Check IP blacklist                                │    │
│  │    b. Check backoff timer                               │    │
│  │    c. Call verify_and_trust_peer()                      │    │
│  │       - Request attestation from peer with nonce        │    │
│  │       - Verify TDX quote (Intel DCAP)                   │    │
│  │       - Verify nonce binding in report_data             │    │
│  │       - Check measurement in registry whitelist         │    │
│  │    d. On success: mark_trusted(node_id)                 │    │
│  │    e. On failure: record_failure() with backoff         │    │
│  │ 4. Sleep until next retry or 30 seconds                 │    │
│  └─────────────────────────────────────────────────────────┘    │
│                            │                                     │
│                            ▼                                     │
│  ┌─────────────────────────────────────────────────────────┐    │
│  │ TrustedPeerRegistry grows as peers are attested         │    │
│  └─────────────────────────────────────────────────────────┘    │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

This phase runs continuously in the background. Attestation is mutual - each node attests every other node.

### Phase 3: Cluster Formation

```
┌─────────────────────────────────────────────────────────────────┐
│                     RaftCoordinator                              │
│                                                                  │
│  1. Wait for >= 2 trusted peers                                 │
│                                                                  │
│  2. Collect trusted peer addresses from registry                │
│                                                                  │
│  3. Discover existing cluster:                                  │
│     - Query each peer's /health endpoint                        │
│     - Look for cluster_size > 0 and leader_id                   │
│                                                                  │
│  4. Decision:                                                   │
│     ┌─────────────────────────────────────────────────────┐     │
│     │ Cluster EXISTS?                                      │     │
│     │   YES: Add leader to Router, wait to be added        │     │
│     │   NO:  Continue to bootstrap decision                │     │
│     └─────────────────────────────────────────────────────┘     │
│                                                                  │
│  5. Bootstrap decision (if no cluster exists):                  │
│     ┌─────────────────────────────────────────────────────┐     │
│     │ Am I the LOWEST node_id?                             │     │
│     │   YES: Initialize cluster with all trusted peers     │     │
│     │   NO:  Wait for bootstrap node to form cluster       │     │
│     └─────────────────────────────────────────────────────┘     │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

**Why lowest node_id?**

- **Deterministic**: All nodes compute the same answer independently
- **Stable**: Node IDs derived from IP addresses don't change
- **No coordination**: No need to elect a "bootstrapper"

### Phase 4: RAFT Operations

```
┌─────────────────────────────────────────────────────────────────┐
│                        Steady State                              │
│                                                                  │
│  ┌─────────────────────────────────────────────────────────┐    │
│  │                    LEADER                                │    │
│  │  - Sends heartbeats every 500ms                         │    │
│  │  - Replicates log entries                               │    │
│  │  - Adds newly-attested peers via add_peer()             │    │
│  │    (triggered by PeerAttestationManager)                │    │
│  └─────────────────────────────────────────────────────────┘    │
│                                                                  │
│  ┌─────────────────────────────────────────────────────────┐    │
│  │                   FOLLOWERS                              │    │
│  │  - Receive heartbeats                                   │    │
│  │  - Replicate log entries                                │    │
│  │  - Start election if heartbeat timeout (1.5-3s)         │    │
│  └─────────────────────────────────────────────────────────┘    │
│                                                                  │
│  ┌─────────────────────────────────────────────────────────┐    │
│  │                    ROUTER                                │    │
│  │  - All RPC passes through trust check                   │    │
│  │  - Untrusted peers → Unreachable error                  │    │
│  │  - OpenRaft handles unreachable peers automatically     │    │
│  └─────────────────────────────────────────────────────────┘    │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

## Adding a New Node to Existing Cluster

When a new node starts and a cluster already exists:

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  New Node   │     │   Leader    │     │  Registry   │
└──────┬──────┘     └──────┬──────┘     └──────┬──────┘
       │                   │                   │
       │ 1. Query bootstrap nodes              │
       │ ──────────────────────────────────────▶
       │                   │                   │
       │◀───────────────── 2. [Node IPs]       │
       │                   │                   │
       │ 3. Mutual attestation                 │
       │ ◀────────────────▶                    │
       │                   │                   │
       │ 4. Both mark_trusted()                │
       │                   │                   │
       │                   │                   │
       │ 5. Leader's PeerAttestationManager    │
       │    calls add_peer()                   │
       │                   │                   │
       │◀── 6. RAFT membership change ────────│
       │                   │                   │
       │ 7. New node is now LEARNER            │
       │                   │                   │
       │◀── 8. Log replication ────────────────│
       │                   │                   │
       │ 9. Promoted to FOLLOWER               │
       │                   │                   │
       ▼                   ▼                   ▼
```

Key insight: The new node doesn't need to "request to join". Once mutually attested:
1. The leader's `PeerAttestationManager` automatically calls `add_peer()`
2. The new node's Router allows RPC to/from the leader
3. RAFT membership change happens automatically

## Security Properties

### Trust Gate

The `Router` is the network-level security boundary:

```rust
// In Router::send_rpc()
if !self.trusted_peers.is_trusted(target).await {
    return Err(Unreachable("Peer not trusted"));
}
```

**Effect**: Untrusted peers cannot:
- Receive heartbeats
- Participate in elections
- Receive log replication
- Send any RAFT messages

### Attestation Requirements

A peer is only added to `TrustedPeerRegistry` after:

1. **Valid TDX quote**: Intel DCAP signature verification passes
2. **Nonce binding**: Nonce is properly bound to `report_data` (prevents replay)
3. **Measurement whitelist**: RTMR hash is in the measurement registry

### Blacklisting

Peers that fail attestation due to malicious behavior are blacklisted:

- Invalid TDX signature
- Nonce mismatch (replay attack attempt)
- Malformed attestation data

Blacklisted IPs cannot reconnect for 24 hours (configurable).

## Failure Scenarios

### Leader Failure

1. Followers detect missing heartbeats (1.5-3s timeout)
2. One or more become CANDIDATE
3. Election proceeds normally
4. New leader elected
5. New leader's `PeerAttestationManager` continues adding new peers

### Network Partition

1. Router blocks RPC to unreachable peers
2. OpenRaft handles quorum calculations
3. Partition with majority continues operating
4. Minority partition cannot make progress
5. On partition heal, logs are reconciled

### Attestation Failure

1. Transient errors (timeout, connection refused): Retry with exponential backoff
2. Security errors (bad signature, nonce mismatch): Blacklist peer
3. Policy errors (measurement not in registry): Skip peer, no blacklist

## Configuration

Key environment variables:

```bash
# Measurement Registry
MEASUREMENT_REGISTRY_URL=http://registry:9000
MEASUREMENT_NAMESPACE=guardian

# Gossip Protocol (optional)
GOSSIP_ENABLED=true
GOSSIP_PULL_INTERVAL_SECS=300
GOSSIP_MAX_PEERS_PER_MESSAGE=50

# IP Blacklist
IP_BLACKLIST_DURATION_SECS=86400  # 24 hours

# RAFT Timing
# (Configured in code)
# heartbeat_interval: 500ms
# election_timeout_min: 1500ms
# election_timeout_max: 3000ms
```

## Metrics

Key Prometheus metrics for monitoring bootstrap:

```
# Trusted peer count
guardian_trusted_peers_count

# Attestation attempts
guardian_peer_attestation_attempts_total{result="success|failure"}

# Cluster state
guardian_raft_state{state="BOOTSTRAPPING|LEARNER|FOLLOWER|CANDIDATE|LEADER"}

# Gossip activity
guardian_gossip_peers_cached
guardian_gossip_advertisements_received_total
```
