# NixOS-Anywhere TDX Configuration

This configuration sets up a NixOS system with:

- Linux kernel 6.16.5 with TDX host support
- QEMU 10.1 with TDX capabilities
- Root user SSH access
- Production-ready base configuration

## Directory Structure

```
nixos-tdx/
├── flake.nix
├── configuration.nix
├── disk-config.nix
└── README.md
```

### Add SSH Keys

Edit `configuration.nix` and add key to `users.users.root.openssh.authorizedKeys.keys`

```bash
# Get your SSH public key
cat ~/.ssh/id_rsa.pub
# or
cat ~/.ssh/id_ed25519.pub

# Add the output to the authorizedKeys.keys array in configuration.nix
```

### Customize Disk Configuration

If your server uses a different disk (not `/dev/sda`), update `disk-config.nix`:

```bash
# Check disk name on target server
lsblk
# Update device = "/dev/sda"; in disk-config.nix accordingly
```

### 4. Deploy

```bash
# Test configuration locally first
nix flake check

# Deploy to target server (replace IP address)
nix run github:nix-community/nixos-anywhere -- \
  --flake .#tdx-server \
  --target-host root@YOUR_SERVER_IP
```

### Verify TDX Setup

After deployment, SSH into your server and verify:

```bash
# Check kernel version
uname -r

# Check TDX module status
dmesg | grep -i tdx

# Check QEMU version
qemu-system-x86_64 --version

# Verify TDX capability
cat /sys/module/kvm_intel/parameters/tdx
```

## Post-Deployment

### Update System

```bash
# On your local machine
cd nixos-tdx
nix flake update

# Make changes and test them in VM
nix build .#nixosConfigurations.tdx-server.config.system.build.vm
./result/bin/run-tdx-server-vm

# If changes are working in VM, then deploy updated config to remote server

nixos-rebuild switch --flake .#tdx-server --target-host root@YOUR_SERVER_IP
```

