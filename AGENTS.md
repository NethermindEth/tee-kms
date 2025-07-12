# Agent Guidelines for TEE Guardian

## Build/Test Commands

- `cargo build` - Build all workspace crates
- `cargo test` - Run Rust unit tests
- `guardian test run` - Run Python E2E tests via SSH to TDX hardware
- Do not run cargo fmt commands (handled by pre-commit hooks)

## Testing Strategy

### Rust Tests (Any Hardware)

- **Location**: `crates/*/src/` (inline with source code)
- **Purpose**: Unit tests for pure logic, algorithms, data validation
- **Principles**:
  - No real TEE required
  - Use mock data for TDX quotes/certificates
  - Test algorithm correctness and serialization
  - Hardware-aware tests expect failure gracefully

### Python Tests (TDX Hardware Required)

- **Location**: `tests/` (root level)
- **Purpose**: E2E workflows, multi-node scenarios, real TDX hardware
- **Principles**:
  - One test = one scenario
  - Direct HTTP calls, minimal abstractions
  - Clear setup/teardown with `guardian vm` commands

## Guardian CLI Requirements

- **Ubuntu-only** - No cross-platform code
- **Python works** - Don't check if installed
- **No abstractions** - Inline everything, avoid sub-functions
- **One file preferred** - Consolidate related functionality
- **Simple bash commands** - Avoid complex logic
- **Minimal error handling** - Basic try/catch only
- **Keep emojis** - Clear user feedback

### Structure

```
guardian_cli/
├── cli.py              # All commands
├── setup.py            # Setup wizard  
├── config.py           # Config management
└── connection_manager.py # Simple SSH
```

## Development Rules

- **Minimal config** - Each line must be critical
- **No utility scripts** - Keep things simple
- **TDX-only** - 5th gen Xeon processors only, no compatibility layers
- **Less is more** - Minimize TCB size

