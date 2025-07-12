# Guardian CLI

Guardian CLI is a command-line tool for managing TDX (Trust Domain Extensions) development environments via SSH. It provides seamless remote VM management, log streaming, and file synchronization capabilities.

## Features

- **SSH Connection Pooling**: Efficient background connection management with automatic reconnection
- **Interactive Setup**: User-friendly configuration wizard for SSH keys and remote servers
- **VM Management**: Start, stop, and monitor Firecracker VMs on remote TDX servers
- **Log Streaming**: Real-time log viewing and management
- **File Synchronization**: Bidirectional file sync with rsync integration
- **TDX Integration**: Built-in TDX device detection and validation

## Installation

From the project root:
```bash
pip install -e .
```

## Quick Start

1. **Initial Setup**
   ```bash
   guardian setup
   ```
   This will guide you through:
   - SSH key selection/generation
   - Remote TDX server configuration
   - Connection testing
   - Workspace setup

2. **Check Status**
   ```bash
   guardian status
   ```

3. **Start a VM**
   ```bash
   guardian vm start --vm-id test-vm --memory 1024 --vcpus 2
   ```

4. **View Logs**
   ```bash
   guardian logs show --vm-id test-vm --follow
   ```

## Commands

### Setup and Configuration
- `guardian setup` - Interactive setup wizard
- `guardian config` - Show current configuration
- `guardian status` - Check system status

### VM Management
- `guardian vm start --vm-id <id>` - Start a Firecracker VM
- `guardian vm stop --vm-id <id>` - Stop a VM
- `guardian vm list` - List all VMs and their status
- `guardian vm console --vm-id <id>` - Connect to VM console

### Log Management
- `guardian logs show --vm-id <id>` - Show VM logs
- `guardian logs show --service <name>` - Show service logs
- `guardian logs show --follow` - Follow logs in real-time
- `guardian logs download --vm-id <id>` - Download logs locally
- `guardian logs list` - List available log files
- `guardian logs clear` - Clear/rotate log files

### File Synchronization
- `guardian sync push --source <dir>` - Push local files to remote
- `guardian sync pull --target <dir>` - Pull remote files locally
- `guardian sync upload --file <path>` - Upload single file
- `guardian sync download --file <path>` - Download single file
- `guardian sync ls` - List remote files

### General
- `guardian exec <command>` - Execute arbitrary command on remote server

## Configuration

Guardian stores its configuration in `~/.guardian/config.yaml`. The setup wizard creates this automatically, but you can also edit it manually:

```yaml
remote:
  host: "your-tdx-server.com"
  username: "ubuntu"
  port: 22
  ssh_key: "/home/user/.ssh/guardian_key"

paths:
  workspace: "/home/ubuntu/guardian-workspace"
  vm_configs: "/home/ubuntu/guardian-workspace/vm-configs"
  logs: "/home/ubuntu/guardian-workspace/logs"
  firecracker: "/home/ubuntu/guardian-workspace/firecracker"

connection:
  pool_size: 3
  keepalive_interval: 30
  timeout: 300
```

## SSH Connection Management

Guardian uses intelligent SSH connection pooling:

- **Background Connections**: Connections stay alive between commands
- **Automatic Reconnection**: Dead connections are detected and replaced
- **Keepalive**: Prevents connection timeouts
- **Connection Reuse**: Multiple operations share connections efficiently

## VM Configuration

VMs can be configured via JSON files or command-line options:

```json
{
  "boot-source": {
    "kernel_image_path": "/path/to/vmlinux.bin",
    "boot_args": "console=ttyS0 reboot=k panic=1 pci=off"
  },
  "drives": [
    {
      "drive_id": "rootfs",
      "path_on_host": "/path/to/rootfs.ext4",
      "is_root_device": true,
      "is_read_only": false
    }
  ],
  "machine-config": {
    "vcpu_count": 2,
    "mem_size_mib": 1024
  }
}
```

## Requirements

- Python 3.8+
- SSH access to a TDX-enabled server
- rsync (for file synchronization)
- Firecracker (on the remote server)

## License

MIT License