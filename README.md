# Distributed TEE Key Management System

A Byzantine fault-tolerant key management system running on Trusted Execution Environments, designed for high-availability cryptographic operations with hierarchical key derivation.

## Architecture Overview

This system implements distributed threshold cryptography across multiple TDX enabled nodes running minimal Linux guests inside Firecracker microVMs. Root keys are protected using Shamir Secret Sharing (3-of-5 threshold) with hierarchical key derivation for application secrets.

## Repository Structure

```
├── Cargo.toml                 # Workspace configuration
├── .gitignore                 # Git ignore patterns
├── crates/
│   ├── tvs-node/              # TEE Verification Service node binary
│   │   ├── Cargo.toml
│   │   └── src/main.rs
│   ├── key-manager/           # Core key management and threshold crypto
│   │   ├── Cargo.toml
│   │   └── src/lib.rs
│   ├── attestation/           # hardware and software attestation logic
│   │   ├── Cargo.toml
│   │   └── src/lib.rs
│   ├── consensus/             # Modified BFT-RAFT consensus implementation
│   │   ├── Cargo.toml
│   │   └── src/lib.rs
│   └── crypto/                # cryptographic primitives
│       ├── Cargo.toml
│       └── src/lib.rs
├── nix/
│   ├── v0.1.0-tdx.nix         # immutable build config for version 0.1.0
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
nix-build nix/v0.1.0-tdx.nix -A guest-image

# Verify build reproducibility  
nix-build nix/v0.1.0.nix -A guest-image --check
```

## Security Considerations

**Trusted Computing Base**: The TCB includes only the minimal kernel/firmware, and a statically-linked Rust binary. All components are measured during boot and verified via remote attestation.

**Build Reproducibility**: All builds use fixed Nix expressions with pinned dependencies. Build artifacts are cryptographically hashed and verified against known-good measurements.

**Attestation Chain**: Boot measurements flow through TPM 2.0 PCRs and are combined with TDX attestation reports for complete platform verification.

## Hardware Requirements

- Intel 4th & 5th gen Scalable Xeon with TDX support
- Minimum 16GB RAM for guest VMs
- NVMe storage for encrypted key material

## Development & Testing

### Quick Start

```bash
# Install dependencies
curl -LsSf https://astral.sh/uv/install.sh | sh
uv run tee-kms install-firecracker

# Launch test cluster
uv run tee-kms launch-cluster

# Run tests
uv run tee-kms test
```

### Available Commands

```bash
# VM Management
uv run tee-kms launch-vm node1      # Launch single VM
uv run tee-kms launch-cluster       # Launch 5-node cluster
uv run tee-kms list-vms            # List running VMs
uv run tee-kms stop-vm node1       # Stop single VM
uv run tee-kms stop-cluster        # Stop entire cluster

# Testing
uv run tee-kms test run            # Run all tests
uv run tee-kms test run --suite basic      # Basic functionality
uv run tee-kms test run --suite consensus  # Consensus tests
uv run tee-kms test run --suite chaos      # Chaos engineering
uv run tee-kms test run --suite performance # Performance tests
uv run tee-kms test health         # Quick health check
```

### Built-in Help

```bash
uv run tee-kms --help             # Main help
uv run tee-kms test --help        # Test commands help
uv run tee-kms launch-vm --help   # Command-specific help
```

### Test Structure

- `tests/test_basic.py` - Health checks, attestation, key derivation
- `tests/test_consensus.py` - Distributed consensus verification
- `tests/test_chaos.py` - Failure injection and recovery
- `tests/test_performance.py` - Load and latency testing

## Current Implementation Status

- [x] Repository structure and build system
- [x] Minimal TDX guest kernel configuration
- [x] Simplified testing framework with uv
- [x] Firecracker VM management utilities
- [ ] TDX attestation & RTMR implementation
- [ ] Threshold cryptography and key management
- [ ] BFT consensus protocol
- [ ] Node discovery and network protocol

## License

[License to be determined]
