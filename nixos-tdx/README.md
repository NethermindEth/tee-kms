# NixOS TDX Configuration

NixOS flake configuration for Intel TDX (Trust Domain Extensions) hosts and development environments.

## Available Configurations

- **`ovh-tdx-development`** - Development environment with TDX-enabled kernel
- **`ovh-tdx-development-bootstrap`** - Bootstrap variant with standard kernel (for nixos-anywhere & initial disk partitioning)

## Bootstrap Process

Installing NixOS with TDX-enabled kernels on bare metal requires a two-stage process because `INTEL_TDX_HOST` requires `KEXEC` to be disabled:

### Stage 1: Bootstrap with nixos-anywhere

```bash
# From your local machine
nixos-anywhere --flake .#ovh-tdx-development-bootstrap root@<ubuntu-host>
```

This uses a standard kernel (with kexec support) to install NixOS with the correct disk layout.

### Stage 2: Switch to TDX kernel

```bash

# Copy the OS configs to the remote host
rsync -av --exclude result --exclude *.qcow2 ./nixos-tdx root@<host>:/root/

# SSH into the newly installed system
ssh root@<host>

# Switch to TDX kernel (requires reboot)
cd /root/nixos-tdx
nixos-rebuild boot --flake .#ovh-tdx-development
reboot
```

After reboot, the system will be running the TDX-enabled kernel.

## Authentication

All auth is handled via SSH.  Add all required keys to the host.nix file under the authorizedKeys config

## Testing Custom Kernel

```bash

cd nixos-tdx
# If on nixos already this command can be simplified to nixos-rebuild build-vm --flake .#tdx-development
nix build .#nixosConfigurations.tdx-development.config.system.build.vm
./result/bin/run-tdx-development-vm

# In another terminal/session
ssh root@localhost -p 2222

```

## Troubleshooting Nixos Kernel Configuration

- nix uses a priority system for defaults.  If a kernel option needs to be overridden, use lib.mkForce
- If you get an error that a kernel option is not available, that is because a dependency of that kernel option is unmet.
  - For example, KEXEC needs to be disabled in order to enable INTEL_TDX_HOST=y
- If you get an error that an option 'expected y got m' that likely means that the option cant be compiled as a modle.
  - This can happen if MODULES=n is set in a super-minimal embedded kernel, or if the option needs to be built in, and cannot be compiled as a module like INTEL_TDX_HOST and INTEL_TDX_GUEST since they modify a bunch of core memory systems

## Deploying Updates

### Kernel or kernel parameter changes

```bash
# From Local Machine with Source-code checked out
rsync -av --exclude result ./nixos-tdx root@<host>:/root/

# SSH into remote TDX Host Machine
ssh root@<host>
cd /root/nixos-tdx

# For changes to kernel, kernel CLI, kernel modules etc...
nixos-rebuild boot --flake .#ovh-tdx-development-bootstrappment
reboot

# For userspace-only changes, nixos will automatically update your system state in place
nixos-rebuild switch --flake .#ovh-tdx-development-bootstrappment

```

## Verify TDX Setup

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


ls /dev/tdx* && ls /dev/sgx*
# Should show:
# /dev/tdx_guest
# /dev/sgx_enclave
# /dev/sgx_provider
```


##
