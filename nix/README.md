# Nix Build System

This directory contains versioned, immutable build configurations for the TEE Key Management System.

## Immutability Principle

**CRITICAL**: Once a version file (e.g., `v0.1.0-tdx.nix`) is released and tagged, any changes to anything will be reflected in a new version. This ensures:

- **Reproducible Builds**: Anyone can rebuild identical binaries from the same version file
- **Security Verification**: TPM measurements remain consistent across builds
- **Audit Trail**: Complete history of all build configurations is preserved
- **Trust**: Users can verify that published binaries match the source

## Build Outputs

Each version file produces:

- **guest-image**: Complete TEE guest image with kernel, initrd, and Firecracker config
- **kernel**: Linux kernel configured for TDX guests
- **tvsNode**: Statically-linked TEE Verification Service binary
- **initrd**: Compressed initial root filesystem
- **verify**: Verification script for build integrity

## Installing Nix

```bash

# Ensure Nix is installed
curl -L https://nixos.org/nix/install | sh

# Add the following to your PATH
# /nix/var/nix/profiles/default/bin
# $HOME/.nix-profile/bin

nix --version
```

## Build Instructions

```bash

# Install rust-overlay for Nix (for pinned Rust versions)
nix-channel --add https://github.com/oxalica/rust-overlay/archive/master.tar.gz rust-overlay
nix-channel --update

nix build --file nix/v0.1.0-tdx.nix
# To verify that builds are deterministic
nix build --file nix/v0.1.0-tdx.nix --keep-failed --rebuild
```

## Version History

| Version | Git Tag | Kernel | Rust   | Status | Notes                  |
|---------|---------|--------|--------|--------|------------------------|
| 0.1.0   | v0.1.0  | 6.6.69 | 1.75.0 | Draft  | Initial implementation |

## Security Considerations

### Source Verification

Each build fetches source code from a specific git tag with cryptographic verification:

```nix
src = pkgs.fetchFromGitHub {
  owner = "nethermindEth";
  repo = "tee-kms";
  rev = "v0.1.0";                                        # Exact git tag
  sha256 = "sha256-AAAA...";                             # Cryptographic hash
};
```

### Dependency Pinning

All dependencies are pinned to exact versions:

- **Kernel**: Specific Linux version with known hash
- **Rust**: Exact toolchain version from rust-overlay, and exact git tag of application code

### TPM Measurements

The kernel configuration directly affects TPM PCR values:

- **PCR 8**: Kernel measurement (affected by config changes)
- **PCR 9**: Kernel command line measurement
- **PCR 10**: Initrd measurement
- **PCR 11**: Application binary measurement

Any change to the kernel config will change PCR 8, requiring updates to attestation verification.

## Troubleshooting

### Build Failures

```bash
# Clean build cache
rm result
nix-collect-garbage -d

nix build --file nix/v0.1.0-tdx.nix

# If clean build succeeds, check for determinism
nix build --file nix/v0.1.0-tdx.nix --keep-failed --rebuild

# If this fails, read the nix store paths of the 2 dirs that failed the comparison
diffoscope /nix/store/...-linux-6.15.4/ /nix/store/...-linux-6.15.4.check/

```

