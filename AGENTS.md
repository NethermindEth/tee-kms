# Agent Guidelines for TEE-KMS

## Build/Test Commands

- `cargo build` - Build all workspace crates
- `cargo test` - Run all tests
- `cargo test -p attestation` - Test specific crate
- `cargo test test_name` - Run single test by name
- Do not run cargo fmt commands.  Those are handled by pre-commit hooks

## E2E Testing Requirements

- **NO UTILITY SCRIPTS IN .nix FILES** - JSON configs go in dev/ directory
- **Keep things simple & no redundancy** - ie, no nix check commands for determinism (handled by nix build --rebuild)
- **Minimal config lines** - Each line must be critical, defend every addition
- **Maximally readable** - Add comments only if it would confuse a senior dev
- **Less is More** - Minimize the size of the TCB whenever possible.  This repo will ONLY be run on 5th gen Xeon processors with TDX.  DO NOT add compatibility, 32bit, etc... Any features/functionality not critical to the service functionality needs to be disabled (ie, video drivers, UDP networking, ...)

