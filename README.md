# TEE Guardian - Distributed Key Management System

A Byzantine fault-tolerant key management system running on Trusted Execution Environments, designed for high-availability cryptographic operations with hierarchical key derivation.

## Architecture Overview

This system implements distributed threshold cryptography across multiple TDX enabled nodes running minimal Linux guests inside Firecracker microVMs. Root keys are protected using Shamir Secret Sharing (3-of-5 threshold) with hierarchical key derivation for application secrets.

## Implementation Plan

### Phase 1: TEE Guardian Core (Current)
**Single Binary Architecture**: `tee-guardian` - A statically-linked Rust binary that runs all services simultaneously.

**Minimal TCB Design**:
- No busybox or shell dependencies
- Direct syscall initialization
- Single static binary as init process
- Firecracker-optimized kernel (42 config options vs 145+)

### Phase 2: Service Evolution
1. **Bootstrap Service** - TDX attestation and node verification
2. **Key Management** - Threshold cryptography and hierarchical derivation
3. **Certificate Authority** - PKI infrastructure for cluster identity
4. **CoCo KBS** - Confidential computing key broker integration

## Repository Structure

```
├── Cargo.toml                 # Workspace configuration
├── .gitignore                 # Git ignore patterns
├── crates/
│   ├── tee-guardian/          # Main service binary (was attestation-service)
│   │   ├── Cargo.toml
│   │   └── src/
│   │       ├── main.rs        # Service orchestrator
│   │       ├── bootstrap/     # Node onboarding & verification
│   │       ├── kms/           # Key management service
│   │       ├── ca/            # Certificate authority
│   │       └── kbs/           # CoCo Key Broker Service
│   ├── attestation/           # TDX attestation logic (keep)
│   │   ├── Cargo.toml
│   │   └── src/lib.rs
│   ├── verification/          # Quote verification (keep)
│   │   ├── Cargo.toml
│   │   └── src/lib.rs
│   ├── crypto/                # Cryptographic primitives
│   │   ├── Cargo.toml
│   │   └── src/lib.rs
│   └── network/               # Secure networking protocols
│       ├── Cargo.toml
│       └── src/lib.rs
├── nix/
│   ├── v0.1.0-tdx.nix         # Simplified build (350→60 lines)
│   └── README.md              # Documentation for Nix build system
├── tests/
│   └── integration/           # Cross-crate integration tests
│       ├── Cargo.toml
│       ├── attestation.rs
│       ├── consensus.rs
│       └── key_management.rs
└── docs/
    ├── kernel-features.md     # Documentation of enabled kernel features
    ├── build-reproducibility.md
    └── security-assumptions.md
```

## Build System

All builds use versioned Nix files for complete reproducibility. Each version file is immutable once released to maintain a permanent build history.

### Building Complete Guest Image

```bash
nix-build nix/v0.1.0-tdx.nix

# Verify build reproducibility  
nix-build nix/v0.1.0-tdx.nix --check
```

### Kernel Configuration Optimizations

**Firecracker + TDX Minimal Config** (42 lines vs 145+):
- **Added Missing**: `CONFIG_VIRTIO_MMIO=y`, `CONFIG_VIRTIO_BLK=y`, `CONFIG_VIRTIO_NET=y`, `CONFIG_KVM_GUEST=y`
- **Removed Bloat**: VirtIO console/vsock/balloon/input (11 lines), redundant paravirt options (8 lines)
- **Eliminated**: Busybox dependency (1MB+ attack surface reduction)

**Build Simplification** (83% reduction):
- 350 lines → 60 lines in nix build
- Single static binary as init process
- Direct syscall initialization (no shell dependencies)

## Security Considerations

**Minimal TCB**: The TCB includes only:
1. Minimal TDX-enabled kernel (42 config options)
2. Single statically-linked `tee-guardian` binary
3. No busybox, shell utilities, or external dependencies

**Build Reproducibility**: All builds use fixed Nix expressions with pinned dependencies. Build artifacts are cryptographically hashed and verified against known-good measurements.

**Attestation Chain**: Boot measurements flow through TDX RTMR registers and are combined with TDX attestation reports for complete platform verification.

## Hardware Requirements

- Intel 4th & 5th gen Scalable Xeon with TDX support
- Minimum 16GB RAM for guest VMs
- NVMe storage for encrypted key material

## Development & Testing

### Quick Start

```bash
# Install dependencies
curl -LsSf https://astral.sh/uv/install.sh | sh
uv run guardian install-firecracker

# Build TEE Guardian system
nix-build nix/v0.1.0-tdx.nix

# Launch test cluster
uv run guardian launch-cluster

# Run tests
uv run guardian test
```

### Available Commands

```bash
# VM Management
uv run guardian launch-vm node1      # Launch single VM
uv run guardian launch-cluster       # Launch 5-node cluster
uv run guardian list-vms             # List running VMs
uv run guardian stop-vm node1        # Stop single VM
uv run guardian stop-cluster         # Stop entire cluster

# Testing
uv run guardian test run             # Run all tests
uv run guardian test run --suite basic      # Basic functionality
uv run guardian test run --suite consensus  # Consensus tests
uv run guardian test run --suite chaos      # Chaos engineering
uv run guardian test health          # Quick health check
```

### Built-in Help

```bash
uv run guardian --help              # Main help
uv run guardian test --help         # Test commands help
uv run guardian launch-vm --help    # Command-specific help
```

### Test Structure

- `tests/test_basic.py` - Health checks, attestation, key derivation
- `tests/test_consensus.py` - Distributed consensus verification
- `tests/test_chaos.py` - Failure injection and recovery

## Implementation Status

### Phase 1: TEE Guardian Core
- [x] Repository structure and build system
- [x] Firecracker-optimized kernel configuration (42 options)
- [x] Simplified nix build (83% reduction in complexity)
- [x] Minimal TCB design (no busybox dependencies)
- [ ] Single binary `tee-guardian` implementation
- [ ] Direct syscall initialization
- [ ] TDX attestation & RTMR implementation

### Phase 2: Service Evolution  
- [ ] Bootstrap service (node verification)
- [ ] Key management service (threshold crypto)
- [ ] Certificate authority (PKI infrastructure)
- [ ] CoCo Key Broker Service integration
- [ ] BFT consensus protocol
- [ ] Network protocol and discovery

## License

[License to be determined]
