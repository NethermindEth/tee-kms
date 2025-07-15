# Agent Guidelines for TEE Guardian

## Build/Test Commands

- `cargo build` - Build all workspace crates (run on remote host)
- `guardian test unit` - Run Rust unit tests in TDX test VM (auto-sync, auto-launch)
- `guardian test integration` - Run Python integration tests against production cluster
- `guardian test chaos` - Run chaos tests against production cluster
- Do not run cargo fmt commands (handled by pre-commit hooks)

## Development Commands

- `guardian setup` - Interactive setup wizard (one-time configuration)
- `guardian ssh` - SSH into test VM for debugging (auto-launch if needed)
- `guardian ssh "command"` - Execute single command in test VM
- `guardian config` - Show current configuration

## Network Commands

- `guardian network setup` - Setup host networking for TDX VMs (requires sudo)
- `guardian network status` - Check network readiness for VM launch
- `guardian network diagnose` - Run comprehensive network diagnostics
- `guardian network cleanup` - Clean up network configuration

## Testing Strategy

### Rust Unit Tests (TDX Hardware)

- **Location**: `crates/*/src/` (inline with source code)
- **Purpose**: Unit tests for algorithms, data validation, TDX functionality
- **Execution**: Always run in TDX test VM via `guardian test unit`
- **Principles**:
  - Test real TDX hardware capabilities
  - Validate TDX quotes/certificates with actual hardware
  - Test algorithm correctness in TDX environment

### Python Integration/Chaos Tests (Production Cluster)

- **Location**: `tests/` (root level)
- **Purpose**: E2E workflows, multi-node scenarios, chaos engineering
- **Execution**: Run against production cluster via `guardian test integration/chaos`
- **Principles**:
  - One test = one scenario
  - Direct HTTP calls, minimal abstractions
  - Automatic cluster setup/teardown
  - Tests use `GUARDIAN_TEST_VM` environment variable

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

