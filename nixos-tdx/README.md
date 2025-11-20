# NixOS TDX Configuration

NixOS configurations for Intel TDX (Trust Domain Extensions) hosts.

## Quick Start

### Installing NixOS on Bare Metal

TDX-enabled kernels require a two-stage install because `INTEL_TDX_HOST` conflicts with `KEXEC`:

**Stage 1: Install with standard kernel**

```bash
# OVH servers (DHCP networking)
nixos-anywhere --flake .#ovh-tdx-development-bootstrap root@<host-ip>

# OpenMetal servers (bonding + VLANs)
# Build custom kexec with networking (~500MB, requires good upload/download speed)
nix build .#nixosConfigurations.open-metal-tdx-dev-kexec.config.system.build.kexecTarball

nixos-anywhere --flake .#open-metal-tdx-dev-bootstrap \
  --kexec ./result/tarball/nixos-kexec-installer-noninteractive-x86_64-linux.tar.gz \
  root@<host-ip>
```

**Stage 2: Switch to TDX kernel**

```bash
# Copy configs to newly installed system
rsync -av --exclude result --exclude '*.qcow2' --exclude flake.lock \
  ./nixos-tdx root@<host-ip>:/root/

# Activate TDX kernel
ssh root@<host-ip>
cd /root/nixos-tdx
nixos-rebuild boot --flake .#ovh-tdx-development  # or .#open-metal-tdx-dev
reboot
```

## Deploying Updates

```bash
# Sync changes
rsync -av --exclude result --exclude '*.qcow2' --exclude flake.lock \
  ./nixos-tdx root@<host-ip>:/root/

ssh root@<host-ip>
cd /root/nixos-tdx

# Kernel/boot changes (requires reboot)
nixos-rebuild boot --flake .#<config-name>
reboot

# Userspace-only changes (no reboot)
nixos-rebuild switch --flake .#<config-name>
```

## Verify TDX

```bash
# Check TDX initialization
dmesg | grep -i tdx
# Expected: "virt/tdx: TDX module initialized"

# Check TDX is enabled
cat /sys/module/kvm_intel/parameters/tdx
# Expected: "Y"

# Verify devices exist
ls /dev/tdx* /dev/sgx*
# Expected: /dev/tdx_guest, /dev/sgx_enclave, /dev/sgx_provider
```

## Available Configurations

- `ovh-tdx-development` - TDX kernel, RAID1 boot, DHCP networking
- `ovh-tdx-development-bootstrap` - Standard kernel (for nixos-anywhere install)
- `open-metal-tdx-dev` - TDX kernel, RAID1 boot, bonding + VLANs
- `open-metal-tdx-dev-bootstrap` - Standard kernel (for nixos-anywhere install)
- `open-metal-tdx-dev-kexec` - Custom kexec installer with networking

## Testing Configurations Locally

```bash
# Build and run VM
nix build .#nixosConfigurations.ovh-tdx-development.config.system.build.vm
./result/bin/run-ovh-tdx-development-vm

# SSH into VM (in another terminal)
ssh root@localhost -p 2222
```

## Adding New Hosts

### 1. Inspect Hardware

```bash
# On target machine, identify NVMe drives
ssh root@<target-ip>

# Create drive inspection script
cat > drive-report.sh << 'EOF'
#!/usr/bin/env bash
for d in /sys/block/nvme*n1; do
  dev=$(basename $d)
  pci=$(readlink -f $d | grep -oE '[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-9]' | tail -n1)
  model=$(cat $d/device/model | xargs)
  serial=$(cat $d/device/serial | xargs)
  size=$(lsblk -ndo SIZE /dev/$dev)
  echo "/dev/$dev -> $pci | $size | nvme-${model}_${serial}"
done
EOF
chmod +x drive-report.sh
./drive-report.sh
```

### 2. Generate Hardware Config

```bash
# On local machine
nix run github:nix-community/nixos-anywhere -- \
  --generate-hardware-config nixos-generate-config \
  ./hardware-configs/<new-host>.nix \
  --target-host root@<target-ip>
```

### 3. Create Host Configuration

Create `hosts/<new-host>.nix` using existing configs as templates. Include:
- Drive IDs and PCI addresses from step 1
- SSH public keys for access
- Network configuration (if complex)

### 4. Test and Deploy

```bash
# Test in VM
nix build .#nixosConfigurations.<new-host>.config.system.build.vm
./result/bin/run-<new-host>-vm

# Deploy to target
nixos-anywhere --flake .#<new-host>-bootstrap root@<target-ip>

# Switch to TDX kernel (Stage 2 above)
```

## Authentication

All authentication uses SSH keys. Add authorized keys to `hosts/<hostname>.nix`:

```nix
config.host.extraAuthorizedKeys = [
  "ssh-ed25519 AAAA... user@host"
];
```

## Troubleshooting

### Kernel Configuration Issues

- **Override priority:** Use `lib.mkForce` to override default kernel options
- **Missing option:** Check dependencies (e.g., `INTEL_TDX_HOST` requires `KEXEC` disabled)
- **"expected y got m":** Option must be built-in, not a module (use `yes` not `module`)

### Network Issues (OpenMetal)

- **Kexec can't reach internet:** Ensure custom kexec includes your bonding/VLAN config
- **Wrong interface names:** Check MAC addresses in `systemd.network.links` match hardware
- **No default gateway:** Verify `networking.defaultGateway` points to correct VLAN interface

### TDX Not Working

```bash
# Check BIOS settings enabled TDX
dmesg | grep -i tdx

# Verify kernel config
zcat /proc/config.gz | grep TDX
# Expected: CONFIG_INTEL_TDX_HOST=y

# Check module loaded
lsmod | grep kvm_intel
cat /sys/module/kvm_intel/parameters/tdx
```
