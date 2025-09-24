# NixOS TDX Configuration

NixOS flake configuration for Intel TDX (Trust Domain Extensions) hosts and development environments.

Installing nixos & TDX enabled kernels on dedicated servers requires 3 steps.

1. Install Ubuntu/Debian via Web-Console.  Add your SSH keys via web interface
2. run nixos-anywhere and install generic nixos on Dedicated/Bare-Metal Server
3. Upload custom nixos-tdx config and run nixos-rebuild switch w/ custom kernel and config

## 🏗️ Build Targets

- **`tdx-development`** - custom INTEL_TDX_HOST kernel with TDX enabled QEMU  
- **`bootstrap`** - Initial deployment configuration (KEXEC support needed for nixos-anywhere)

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

## Deploying Updated System Configs

```bash

# Push flake to remote machine
rsync -av --exclude result --exclude flake.lock --exclude *.qcow2 ./nixos-tdx root@<remote-machine>:/root/nixos-tdx

ssh root@<remote-machine>
# The nixos-rebuild switch boot command waits until reboot to activate the new config/generation
# Useful if the kernel or kernel params have changed
nixos-rebuild switch boot --flake .#tdx-development

# If just userspace apps/packages/config has changed, then regular nixos-rebuild switch works perfectly
nixos-rebuild switch --flake .#tdx-development

```

### 3. Verify TDX Setup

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

