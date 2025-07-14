# Agent Guidelines for TEE Guardian

## Build/Test Commands

- `cargo build` - Build all workspace crates
- `cargo test` - Run Rust unit tests
- `guardian test unit --vm <vm-name>` - Run Rust tests in persistent TDX VM
- `guardian test integration --vm <vm-name>` - Run Python E2E tests via SSH to TDX hardware
- Do not run cargo fmt commands (handled by pre-commit hooks)

## Persistent VM Commands

- `guardian vm start --vm-id <name>` - Start persistent TDX VM with SSH access
- `guardian vm stop --vm-id <name>` - Stop persistent VM
- `guardian vm list` - List all VMs and their status
- `guardian vm status --vm-id <name>` - Check detailed VM status
- `guardian ssh <vm-name>` - Open interactive SSH session to VM
- `guardian ssh <vm-name> "command"` - Execute single command in VM
- `guardian sync --vm <vm-name>` - Sync code to VM
- `./scripts/setup-test-cluster.sh` - Start 5-node test cluster
- `./scripts/stop-test-cluster.sh` - Stop test cluster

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
  - Use persistent VMs for faster test cycles
  - Tests detect VM mode via `GUARDIAN_TEST_VM` environment variable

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

