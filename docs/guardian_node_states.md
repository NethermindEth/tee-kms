# Guardian Node States

This document describes the states a Guardian node transitions through during its lifecycle. The Guardian implements a minimal set of application-level states on top of the core RAFT consensus states provided by OpenRaft.

## State Overview

Guardian nodes have **6 distinct states**:

### Application States (Pre-RAFT)
- **BOOTSTRAPPING** - Node initialization and trust establishment
- **INVALID** - Node cannot join due to security or configuration issues

### RAFT Consensus States (from OpenRaft)
- **LEARNER** - Non-voting member receiving log replication
- **FOLLOWER** - Voting member receiving leader heartbeats
- **CANDIDATE** - Node seeking election as leader
- **LEADER** - Elected leader managing the cluster


# --- Node States ---
### BOOTSTRAPPING

Node is starting up and establishing trust before joining the RAFT cluster.

**Activities:**
- Initialize logging and metrics systems
- Check TDX platform availability
- Discover network identity (IP address, node ID)
- Generate ephemeral node keypair (ECDSA P-256)
- Generate TDX quote with keypair hash in REPORTDATA (identity binding)
- Verify quote signature chain (DCAP: AK -> PCK -> Intel Root CA)
- Query measurement registry to verify RTMRs are whitelisted
- Discover existing cluster members from registry

**Duration:** Typically 5-10 seconds

**Endpoints:**
- `/health` - Basic health check

**Next States:**
- `LEADER` - No peers found in registry (first node), initializes single-member cluster
- `LEARNER` - Peers found, successfully joins cluster via mutual attestation
- `INVALID` - Attestation fails or measurements not trusted

**Failure Modes:**
- TDX platform unavailable
- Network connectivity issues
- Measurement registry unreachable (retries with backoff)

---

### LEARNER

Non-voting cluster member receiving log replication from the leader.

**Purpose:**
- Catch up on cluster state without affecting quorum
- Safe way to add new nodes (can be removed without quorum impact)
- Automatically promoted to voting member (FOLLOWER) once caught up

**RAFT Operations:**
- Receive `AppendEntries` RPCs from leader
- Replicate and apply log entries to state machine
- Cannot vote in elections
- Does not count toward quorum calculations

**Duration:** Typically 10-60 seconds depending on log size

**Endpoints:**
- `/health` - Returns health status with node_id
- `/metrics` - Prometheus metrics
- `/consensus/status` - Read-only cluster status

**Next States:**
- `FOLLOWER` - Promoted to voter by leader after catching up
- `BOOTSTRAPPING` - Connection to leader lost before promotion

---

### FOLLOWER

Voting cluster member receiving regular heartbeats from the leader.

**This is the steady state for most nodes in a healthy cluster.**

**RAFT Operations:**
- Receive heartbeat `AppendEntries` RPCs every 500ms
- Respond to `RequestVote` RPCs during elections
- Reset election timeout on each heartbeat
- Apply committed log entries to state machine
- Serve read requests (potentially stale)

**Next States:**
- `FOLLOWER` - Continues receiving heartbeats (normal operation)
- `CANDIDATE` - Heartbeat timeout expires and leader presumed failed
- `LEARNER` - Demoted by leader (rare, membership change)

---

### CANDIDATE

Node requesting votes to become the new cluster leader.

**Trigger:**
- Election timeout expired (no heartbeat from leader for 1.5-3 seconds)

**RAFT Operations:**
- Increment term
- Vote for self
- Send `RequestVote` RPC to all peers
- Need majority votes to win: ⌈(cluster_size + 1) / 2⌉

**Election Process:**
- Voters grant votes if: requester's term ≥ voter's term, voter hasn't voted this term, requester's log is up-to-date
- Random election timeout (1.5-3s) prevents split votes

**Duration:** 1.5-3 seconds per election attempt, may retry multiple times

**Endpoints:**
- `/health` - Returns health with candidate status
- `/metrics` - Prometheus metrics

**Next States:**
- `LEADER` - Won majority votes
- `FOLLOWER` - Another node won election (discovered higher term) or received heartbeat from valid leader
- `CANDIDATE` - Split vote (no majority), start new election after timeout

**Failure Modes:**
- Split votes (multiple candidates, no winner)
- Network partition preventing majority contact
- Continuous elections indicate cluster instability

---

### LEADER

Elected leader managing the cluster and replicating state.

**Achieved by:**
- Winning election (received majority votes)
- Bootstrapping as first node (single-member cluster)

**RAFT Operations:**
- Send heartbeat `AppendEntries` every 500ms to all followers
- Accept write operations and append to log
- Replicate log entries to followers
- Commit entries when majority acknowledges
- Track follower progress (matchIndex, nextIndex)
- Handle membership changes

**Leader Responsibilities:**
- Add newly-attested peers via `add_peer()` (called by `PeerAttestationManager`)
- Promote learners to voters when caught up
- Maintain cluster health

**Note:** The leader does not verify attestations directly. The `PeerAttestationManager` handles all attestation verification and calls `add_peer()` when a new peer is attested.

**Next States:**
- `LEADER` - Continues as long as maintains contact with majority
- `FOLLOWER` - Discovered higher term or lost majority contact

---

### INVALID

Terminal state for nodes that cannot operate due to security or configuration issues.

**Causes:**
- Measurement hash not in registry whitelist (untrusted code)
- TDX attestation generation or verification failed
- Node on revocation list
- Critical configuration errors
- Required resources unavailable

**Behavior:**
- Node continues running but cannot join cluster
- Useful for diagnostics and debugging
- Operator intervention required to resolve

**Recovery:**
- Update to trusted software version with registered measurements
- Fix configuration issues
- Remove from revocation list
- Restart node after fixes applied

**Endpoints:**
- `/health` - Returns failed status with error reason
- `/metrics` - Basic metrics
- `/guardian_node/attestation/{nonce}` - Can still generate attestation for debugging

**This is a terminal security state. The node will not automatically recover.**

---

## State Transition Diagram

```mermaid
stateDiagram-v2
    [*] --> BOOTSTRAPPING: Service Start

    BOOTSTRAPPING --> LEADER: No peers found<br/>(First node)
    BOOTSTRAPPING --> LEARNER: Peers found<br/>Join succeeds
    BOOTSTRAPPING --> INVALID: Measurement untrusted<br/>Attestation failed

    LEARNER --> FOLLOWER: Promoted to voter
    LEARNER --> BOOTSTRAPPING: Leader connection lost

    FOLLOWER --> FOLLOWER: Heartbeats continue
    FOLLOWER --> CANDIDATE: Heartbeat timeout<br/>(1.5-3s)

    CANDIDATE --> LEADER: Won election<br/>(Majority votes)
    CANDIDATE --> FOLLOWER: Lost election<br/>Higher term found
    CANDIDATE --> CANDIDATE: Split vote<br/>Retry election

    LEADER --> LEADER: Maintain majority
    LEADER --> FOLLOWER: Higher term discovered

    note right of BOOTSTRAPPING
        Application State:
        - TDX attestation
        - Registry verification
        - Peer discovery
    end note

    note right of LEARNER
        RAFT State:
        Non-voting member
        Catching up on logs
    end note

    note right of FOLLOWER
        RAFT State:
        Steady state for
        most nodes
    end note

    note right of LEADER
        RAFT State:
        Single leader per term
        Handles joins/writes
    end note
```



## Join Process Detail

When a node joins an existing cluster:

1. **BOOTSTRAPPING**: Node starts, generates ephemeral keypair, creates TDX quote with keypair hash in REPORTDATA
2. **Mutual attestation**: `PeerAttestationManager` discovers and attests other nodes (verifies quote signature chain and REPORTDATA binding)
3. **Trust established**: Both nodes add each other to `TrustedPeerRegistry` with verified public keys
4. **Router allows RPC**: Once trusted, RAFT messages can flow
5. **Leader adds peer**: Leader's `PeerAttestationManager` calls `add_peer()`
6. **LEARNER**: Added to cluster as non-voting member, receives log replication
7. **FOLLOWER**: Promoted to voting member once caught up

**Key insight**: The RAFT layer doesn't verify attestations. The `Router` blocks all RPC to untrusted peers, so untrusted nodes simply appear as "unreachable" to OpenRaft.

**Identity binding**: TDX measurements (MRTD, RTMRs) are deterministic for identical software. The REPORTDATA field binds an ephemeral keypair to the attestation, providing per-instance uniqueness. Without this binding, two identical TDX VMs would have indistinguishable attestations.

If attestation fails → peer is not added to `TrustedPeerRegistry` → Router blocks all RPC → node cannot join cluster
