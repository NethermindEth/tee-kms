# NixOS TDX Configuration

NixOS configurations for Intel TDX (Trust Domain Extensions) hosts.


## Installing NixOS on Bare Metal



### Install bootstrap kernels

TDX-enabled kernels require a two-stage install because `INTEL_TDX_HOST` conflicts with `KEXEC`:

The bootstrap system uses default kernel with KEXEC, and sets up nixos and make it possible to nixos-rebuild boot ...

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

### Switch to TDX Kernel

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

### Deploying Updates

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

### Verify TDX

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

## Intel Trust Authority Remote Attestation

This NixOS configuration uses **Intel Trust Authority** for TDX remote attestation. Intel Trust Authority is a free, cloud-based attestation service that eliminates the need for self-hosted PCCS, MPA, and QGS services.


## Guest VM Attestation Setup

### Obtain Intel Trust Authority API Key

1. Register at [portal.trustauthority.intel.com](https://portal.trustauthority.intel.com) (US) or [portal.eu.trustauthority.intel.com](https://portal.eu.trustauthority.intel.com) (EU)
2. Create an **Attestation API Key** (free tier available)

### Deploy API Key to Guest VM

```bash
# On guest VM (or via deployment script)
echo 'YOUR_API_KEY_HERE' | sudo tee /var/lib/trustauthority-secrets/api-key > /dev/null
sudo chmod 600 /var/lib/trustauthority-secrets/api-key

# Activate configuration
sudo nixos-rebuild switch
```

Configuration is managed declaratively in `guest-vm.nix`:
```nix
services.trustauthority = {
  enable = true;
  region = "us";  # or "eu"
};
```

### Test Attestation

#### Collect Evidence (TD Quote)

```bash
trustauthority-cli evidence --config /etc/trustauthority/config.json --tdx
```

#### Request Attestation Token

```bash
trustauthority-cli token --config /etc/trustauthority/config.json --tdx
```

Successful output returns a JWT attestation token proving the VM is running in a genuine Intel TDX environment.

See `trustauthority-cli --help` for advanced options (event logs, verification, etc.).

---

## Verification on Host

The host needs no attestation services, but you can verify TDX is working:

```bash
# Verify TDX kernel module loaded
dmesg | grep -i tdx
# Expected: "virt/tdx: module initialized"

# Verify TSM interface exists
ls /sys/kernel/config/tsm/report/
# Expected: provider, privlevel, privlevel_floor

# Check TSM provider
cat /sys/kernel/config/tsm/report/provider
# Expected: tdx_guest
```

---

## Benefits of Intel Trust Authority

✅ **Zero Host Infrastructure** - No PCCS, MPA, or QGS services to maintain
✅ **Vendor Independence** - Attestation separate from cloud/hosting provider
✅ **Multi-Cloud Ready** - Works on GCP, Azure, AWS, bare-metal
✅ **Free Tier Available** - No cost for development and testing
✅ **Simplified Deployment** - Just need API key in guest VMs
✅ **Cloud-Native** - RESTful API for integration with your services
✅ **Automatic Updates** - Intel maintains certificate chains and policies

---

## Troubleshooting

### Guest VM Cannot Generate Quote

**Symptoms**: `trustauthority-cli evidence --tdx` fails

**Check TSM interface**:
```bash
# Inside guest VM
ls /sys/kernel/config/tsm/report/
cat /sys/kernel/config/tsm/report/provider
# Expected: tdx_guest
```

**Solution**: Ensure guest kernel has TDX support (`dmesg | grep tdx`)

### API Connection Failures

**Symptoms**: "Connection refused" or timeout errors

**Check internet connectivity**:
```bash
# Inside guest VM
curl -v https://api.trustauthority.intel.com
```

**Solutions**:
- Verify guest VM has internet access
- Check firewall rules allow HTTPS (443)
- Verify API URL matches your region (US vs EU)
- Check proxy settings if behind corporate firewall

### Invalid API Key

**Symptoms**: "401 Unauthorized" or "403 Forbidden"

**Solutions**:
- Verify API key file at `/var/lib/trustauthority-secrets/api-key`
- Ensure you created an **Attestation API Key** (not Admin API Key)
- Run `sudo nixos-rebuild switch` after updating key file

---

## Additional Resources

- [Intel Trust Authority Documentation](https://docs.trustauthority.intel.com)
- [GitHub: trustauthority-client-for-go](https://github.com/intel/trustauthority-client-for-go)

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
