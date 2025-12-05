# TEE Guardian - Distributed Key Management System

A Byzantine fault-tolerant key management system running on Trusted Execution Environments, designed for high-availability cryptographic operations with hierarchical key derivation.

## Architecture Overview

This system implements distributed threshold cryptography across multiple TDX guest VMs. Root keys are protected using Shamir Secret Sharing (3-of-5 threshold) with hierarchical key derivation for application secrets.

**Minimal TCB Design**:
- No busybox or shell dependencies
- Single static binary distribution

## Service Functionality
1. **Bootstrap Service** - Allows untrusted TEEs to Attest & Verify each other & bootstrap the cluster.
2. **Key Management** - Threshold cryptography and hierarchical derivation
3. **Certificate Authority** - Verifies TEE attestation reports & Measurements, and issues certificates to TEE nodes


### Key Management

Key Management is a key architecture descision for TEE applications that need to persist data.  For cache style data, the CPU hardware
keys can be used, but if that CPU dies, there is no way to recover that data.  A managed/cloud HSM service
is a common solution to this problem.  This bundles the key-management and attestation/verification into one highly
available service

The Root Key is used for deriving all other keys and certificates.  As long as this Root Keys is reconstuctable, all
other keys in the cluster can be reconstructed.  This Root Key is sharded amongst the guardians, so a compromized TEE
instance only has access to intermediate keys that can be rotated

Keys are broken into namespaces.  Each namespace has its own MesurementWhitelist where trusted Software & Hardware Measurements
are registered, revoked, and updated.  For a CoCo Kubernetes cluster, the MeasurementWhitelist would have the Kata-Container
measurements and the list of CPUs that are deployed in that cluster.  Any TEE must authenticate to this namespace
before reciving a key to encrypt a volume, sign a transaction, etc...


### Certificate Authority

The Certificate Authority allows TEEs to use certificates for identity and authentication.
Each Application-Namespace has a distinct certificate, so TEEs only need to verify that their certificates
where both signed by the trusted namespace certificate to guarantee that they are both using supported TEEs and
the correct Software Stack.

This replaces attestation and measurement infrastructure for TEE applications with an `openssl verify` command, and populating
the trusted certificate store with the Root & Namespace Certificate

These certificates can be reused in multiple places, including attested TLS, nebula networking, and authenticating to the secret management
service without requiring a new attestation report.


**Key Derivation Strategy**:

```mermaid

%%{init: {"flowchart": {"defaultRenderer": "elk"}} }%%

flowchart LR
    subgraph "Guardian Cluster"
        rootshares@{ shape: processes, label: "Root-Key Shares" }

        subgraph "Root Key Isolation"
            clustercomment@{ shape: braces, label: "Root Key is only reassembled<br>to generate/rotate child keys" }
             rootkey("Root Key<br>(Never Written to Disk)") --> rootcertkey("Root Certificate Key")
        end

        rootshares --> rootkey

        subgraph "Guardian Node"
            nodecomment@{ shape: braces, label: "Persisted to Disk<br>& Encrypted with<br>Hardware Keys" }
            rootkey--> namespacekeyk8s("Namespace Key<br>(K8s-Staging)")
            rootkey--> namespacekeybulidernet("Namespace Key<br>(Bulidernet)")

            namespacekeyk8s --> pvckey1("Encrypted PVC Key<br>backend_app__sqlite")
            namespacekeyk8s --> pvckey2("Encrypted PVC Key<br>pricing_service__pg_data")
            namespacekeyk8s --> pvckey3("Encrypted PVC Key<br>pricing_service__pg_wal")
            namespacekeyk8s --> k8scertkey("K8s Cert Key")

        end

        attestations{{"Attestation Verification<br>Endpoint"}}
        keyrequests{{"Key Request<br>Endpoint"}}

        pvckey1 <--> keyrequests
        pvckey2 <--> keyrequests
        pvckey3 <--> keyrequests

    end


    %% subgraph "Measurement Whitelist"
    %%     whitelistcomment@{ shape: braces, label: "Whitelisted TDX Measurements<br>(Onchain ETH contract)<br>Immutable & HA Registry" }
    %%     whitelist1("Guardian Node Measurements<br>(Minimal rust-binary + Kernel images)")
    %%     whitelist2("K8s-Staging Measurementse<br>(Kata Images)")
    %%     whitelist3("Buildernet Measuremenets<br>(mkosi Images)")
    %% end


    subgraph "CoCo Kubernetes Cluster"
        subgraph "CoCo TDX Node"
            katavm1("Kata TDX VM<br>(K8s Runtime inside TDX)")
            katavm2("Kata TDX VM<br>(K8s Runtime inside TDX)")
        end

        cocokbs{{"Key Broker Service"}}
        katavm1 -->|Register New<br>Schedulable Node| cocokbs
        katavm2 -->|Request Data<br>Encryption Key| cocokbs
        cocokbs --> attestations
        cocokbs --> keyrequests
    end

```

## Bootstrap Sequence

One of the core abilities is the ability to bootstrap a cluster via mutual remote attestation.  This allows 2 untrusted nodes to verify each-others attestation reports,
peer, and then begin generating and managing the cluster keys

```mermaid
sequenceDiagram
    participant A as TEE Guardian A
    participant B as TEE Guardian B
    participant C as TEE Guardian C

    A->>B: Attestation Report
    Note over B: Verify Attestation Report
    B->>A: Attestation Report
    Note over A: Verify Attestation report

    A->>B: Bootstrap Request w/ Pubkey
    B->>A: Bootstrap Response w/ Pubkey
    B->>A: Elect as Leader
    Note over A: Node A is Leader
    Note over A: Generate Root Key
    A->>B: Send full Root Key
    Note over A,B: Cluster Fully Operational

    Note over C: Node C Online & Initiates Cluster Join

    C->>A: Join Request w/ Attestation Report & Pubkey
    A->>B: Forward Join Request & Attestation report
    Note over A,B: Verify Attestation Report
    A->>B: Root Key Share
    Note over B: Store Key Share<br>Discard Old Key
    A->>C: Root Key Share
    Note over A: Store Key Share<br>Discard Old Key

    Note right of A: Root Key Sharded (2 of 3)

```

## Build System

All builds use versioned Nix files for complete reproducibility. Each version file is immutable once released to maintain a permanent build history.

### Building Complete Guest Image

```bash
nix-build nix/v0.1.0-tdx.nix

# Verify build reproducibility
nix-build nix/v0.1.0-tdx.nix --check
```

**Attestation Chain**: Boot measurements flow through TDX RTMR registers and are combined with TDX attestation reports for complete platform verification.
