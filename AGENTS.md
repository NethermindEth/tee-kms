# Agent Guidelines for TEE Guardian

## Architecture

```
Local Machine
  └─ rsync → Guest VM (via ProxyJump)
       └─ NixOS TDX VM (port 2222)
            └─ /workspace (code synced here)
            └─ cargo test runs here
```

## Build/Test Commands

- `guardian test unit` - Sync code to guest VM, run Rust tests (auto-launch VM if needed)
- `guardian test integration` - Run Python integration tests in guest VM
- `cargo build` - NOT run on remote host, only in guest VM
- Do not run cargo fmt commands (handled by pre-commit hooks)

## Development Commands

- `guardian setup` - Interactive setup wizard (one-time configuration)
- `guardian ssh` - SSH directly into guest VM via ProxyJump
- `guardian ssh "command"` - Execute single command in guest VM
- `guardian config` - Show current configuration
- `guardian vm status` - Check guest VM status
- `guardian vm kill` - Stop guest VM (rarely needed)

## Testing Strategy

### Rust Unit Tests (Guest VM)

- **Location**: `crates/*/src/` (inline with source code)
- **Purpose**: Unit tests for algorithms, data validation, TDX functionality
- **Execution**: Always run in NixOS guest VM via `guardian test unit`
- **Workflow**:
  1. Code synced to guest VM via ProxyJump rsync
  2. cargo test runs inside guest VM
  3. Output streamed back to local CLI
- **Principles**:
  - Test in persistent TDX environment
  - Incremental Cargo builds cached in guest VM
  - Guest VM never killed (stays running for fast iterations)

### Python Integration Tests (Guest VM)

- **Location**: `tests/` (root level)
- **Purpose**: E2E workflows, multi-node scenarios
- **Execution**: Run in guest VM via `guardian test integration`
- **Principles**:
  - One test = one scenario
  - Direct HTTP calls, minimal abstractions
  - Runs in same guest VM as unit tests

## Guardian CLI Requirements

- **Minimal code** - Fewest lines possible
- **Direct SSH** - ProxyJump for all guest VM access
- **No remote workspace** - Remote host only has nixos-tdx/
- **Guest VM persistence** - Never kill VM, only launch if missing
- **Simple** - Inline everything, no abstractions

## Guest VM Details

- **Location**: `nixos-tdx/guest-vm.nix`
- **Boot**: Full NixOS with systemd-boot + GPT
- **Tooling**: cargo, rustc, git, neovim, tmux
- **SSH**: Inherits keys from `nixos-tdx/common.nix`
- **Persistence**: Disk-backed, stays running
- **Access**: Port 2222 on remote host → port 22 in guest

## Sync Strategy

- **Method**: rsync with ProxyJump
- **Command**: `rsync -e "ssh -o ProxyJump=user@host -p 2222" ./ root@localhost:/workspace/`
- **Direction**: Local → Guest VM (skips remote host)
- **Trigger**: Every `guardian test unit` or manual sync
- **Benefits**: Direct, simple, fast

## Development Rules

- **Minimal everything** - Fewest lines, simplest approach
- **No state on remote** - Only nixos-tdx/ repo, no guardian workspace
- **Guest VM is persistent** - Like a remote dev box
- **ProxyJump all the things** - Direct access to guest VM

