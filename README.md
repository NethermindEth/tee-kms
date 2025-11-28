# TEE Guardian - Distributed Key Management System

A Byzantine fault-tolerant key management system running on Trusted Execution Environments, designed for high-availability cryptographic operations with hierarchical key derivation.

## Architecture Overview

This system implements distributed threshold cryptography across multiple TDX enabled nodes running minimal Linux guests inside Firecracker microVMs. Root keys are protected using Shamir Secret Sharing (3-of-5 threshold) with hierarchical key derivation for application secrets.

## Implementation Plan

### Phase 1: TEE Guardian Core (Current)
**Single Binary Architecture**: `tee-guardian` - A statically-linked & reproducibile rust binary with a minimal TCB.

**Minimal TCB Design**:
- No busybox or shell dependencies
- Direct syscall initialization
- Single static binary as init process

### Phase 2: Service Evolution
1. **Bootstrap Service** - TDX attestation and node verification.  Allows 2 untrusted TEEs to verify each other's attestation reports & bootstrap the cluster.
2. **Key Management** - Threshold cryptography and hierarchical derivation
3. **Certificate Authority** - Full-featured Certificate Authority that verifies TEE attestation reports & provides short-lived certificates for cluster identity.
  - This Certificate Authority will power a CoCo Kubernetes distribution
  - Can also power privete overlay networks via nebula.  (ie. guarantees that any host on the 10.0.100.0/32 network is a valid TEE with a trusted software stack)


## Build System

All builds use versioned Nix files for complete reproducibility. Each version file is immutable once released to maintain a permanent build history.

### Building Complete Guest Image

```bash
nix-build nix/v0.1.0-tdx.nix

# Verify build reproducibility
nix-build nix/v0.1.0-tdx.nix --check
```

**Build Reproducibility**: All builds use fixed Nix expressions with pinned dependencies. Build artifacts are cryptographically hashed and verified against known-good measurements.

**Attestation Chain**: Boot measurements flow through TDX RTMR registers and are combined with TDX attestation reports for complete platform verification.

