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

## Usage Instructions

### 1. Setup

```bash
# Create project directory
mkdir nixos-tdx && cd nixos-tdx

# Create the files above
# Copy the content into flake.nix, configuration.nix, and disk-config.nix
```

### 2. Add Your SSH Keys

Edit `configuration.nix` and replace the placeholder SSH keys:

```bash
# Get your SSH public key
cat ~/.ssh/id_rsa.pub
# or
cat ~/.ssh/id_ed25519.pub

# Add the output to the authorizedKeys.keys array in configuration.nix
```

### 3. Customize Disk Configuration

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

### 5. First Build Notes

On first build, you'll get hash mismatches. Update the sha256 values in `configuration.nix`:

1. Replace `lib.fakeSha256` with the correct hash shown in the error
2. Rebuild and deploy again

### 6. Verify TDX Setup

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
nixos-rebuild switch --flake .#tdx-server --target-host root@YOUR_SERVER_IP
```

### Add TDX Virtual Machines

Your system is now ready to run TDX VMs using QEMU with the custom kernel and TDX support enabled.

## Security Notes

- This configuration disables password authentication
- Root login is enabled via SSH keys only
- Firewall is enabled with only SSH allowed
- AppArmor is enabled for additional security
- Regular security updates should be applied by updating the flake

## Customization

- Add your applications to `environment.systemPackages`
- Configure additional services as needed
- Adjust firewall rules for your specific use case
- Consider adding monitoring and logging solutions