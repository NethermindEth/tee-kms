# NixOS TDX Configuration

NixOS flake configuration for Intel TDX (Trust Domain Extensions) hosts and development environments.

## 🏗️ Available Configurations

- **`ovh-tdx-development`** - Development environment with TDX-enabled kernel
- **`ovh-tdx-development-bootstrap`** - Bootstrap variant with standard kernel (for nixos-anywhere)

## 📦 Bootstrap Process

Installing NixOS with TDX-enabled kernels on bare metal requires a two-stage process because `INTEL_TDX_HOST` requires `KEXEC` to be disabled:

### Stage 1: Bootstrap with nixos-anywhere

```bash
# From your local machine
nixos-anywhere --flake .#ovh-tdx-development-bootstrap root@<ubuntu-host>
```

This uses a standard kernel (with kexec support) to install NixOS with the correct disk layout.

### Stage 2: Switch to TDX kernel

```bash
# SSH into the newly installed system
ssh root@<host>

# Copy the TDX configuration
rsync -av --exclude result ./nixos-tdx root@<host>:/root/

# Switch to TDX kernel (requires reboot)
cd /root/nixos-tdx
nixos-rebuild boot --flake .#ovh-tdx-development
reboot
```

After reboot, the system will be running the TDX-enabled kernel.

## Authentication

All auth is handled via SSH.  Add all required keys to common.nix under the authorizedKeys.keys config

## Testing Custom Kernel

```bash

cd nixos-tdx
nix build .#nixosConfigurations.tdx-development.config.system.build.vm
./result/bin/run-tdx-development-vm

# In another terminal/session
ssh root@localhost -p 2222

```

## Troubleshooting

- If you get an error that a kernel option is not available, that is because a dependency of that kernel option is unmet.
  - For example, KEXEC needs to be disabled in order to enable INTEL_TDX_HOST=y
- If you get an error that an option 'expected y got m' that likely means that the option cant be compiled as a modle.
  - This can happen if MODULES=n is set in a super-minimal embedded kernel, or if the option needs to be built in, and cannot be compiled as a module like INTEL_TDX_HOST and INTEL_TDX_GUEST since they modify a bunch of core memory systems

## 🔄 Deploying Updates

### Kernel or kernel parameter changes

```bash
rsync -av --exclude result ./nixos-tdx root@<host>:/root/
ssh root@<host>
cd /root/nixos-tdx
nixos-rebuild boot --flake .#ovh-tdx-development
reboot
```

### Userspace changes only

```bash
rsync -av --exclude result ./nixos-tdx root@<host>:/root/
ssh root@<host>
cd /root/nixos-tdx
nixos-rebuild switch --flake .#ovh-tdx-development
```

## ✅ Verify TDX Setup

```bash
# Check TDX initialization
dmesg | grep -i tdx

# Should show:
# virt/tdx: BIOS enabled: private KeyID range [32, 64)
# virt/tdx: TDX module initialized

# Check TDX parameter
cat /sys/module/kvm_intel/parameters/tdx
# Should show: Y

# Test QEMU TDX support
qemu-system-x86_64 -machine help | grep tdx
# Should should tdx-guest
```
