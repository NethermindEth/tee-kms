# TDX Attestation Testing Guide

This guide provides end-to-end testing instructions for TDX attestation using Firecracker.

## Prerequisites

- Nix package manager
- Firecracker binary (v1.0+)
- TDX-capable hardware (5th gen Intel Xeon with TDX enabled)

## Build the TDX System

```bash
# Build TDX system with Firecracker and QEMU compatibility
nix-build nix/v0.1.0-tdx.nix

# This creates:
# - result/vmlinux (Uncompressed ELF kernel - Firecracker compatible)
# - result/rootfs.img (Initramfs with verification binary)
# - result/bzImage (Compressed kernel - for QEMU/KVM)
```

**Firecracker**: Use `result/vmlinux` + `result/rootfs.img`  
**QEMU/KVM**: Use `result/bzImage` + `result/rootfs.img` or launch `result/rootfs.img` directly

## Start Firecracker VM

### Method 1: API-based Configuration (Recommended for Production)

```bash
# Create firecracker socket
rm -f /tmp/firecracker.socket

# Start firecracker daemon
firecracker --api-sock /tmp/firecracker.socket &

# Configure boot source
curl --unix-socket /tmp/firecracker.socket -i \
  -X PUT 'http://localhost/boot-source' \
  -H 'Accept: application/json' \
  -H 'Content-Type: application/json' \
  -d '{
    "kernel_image_path": "./result/vmlinux",
    "boot_args": "console=ttyS0 reboot=k panic=1 pci=off init=/init intel_iommu=on"
  }'

# Configure root drive (initramfs)
curl --unix-socket /tmp/firecracker.socket -i \
  -X PUT 'http://localhost/drives/rootfs' \
  -H 'Accept: application/json' \
  -H 'Content-Type: application/json' \
  -d '{
    "drive_id": "rootfs",
    "path_on_host": "./result/rootfs.img",
    "is_root_device": true,
    "is_read_only": true
  }'

# Configure machine resources (minimal for TCB)
curl --unix-socket /tmp/firecracker.socket -i \
  -X PUT 'http://localhost/machine-config' \
  -H 'Accept: application/json' \
  -H 'Content-Type: application/json' \
  -d '{
    "vcpu_count": 1,
    "mem_size_mib": 512
  }'

# Start the VM
curl --unix-socket /tmp/firecracker.socket -i \
  -X PUT 'http://localhost/actions' \
  -H 'Accept: application/json' \
  -H 'Content-Type: application/json' \
  -d '{
    "action_type": "InstanceStart"
  }'
```

### Method 2: Configuration File (Simpler for Testing)

```bash
# Launch directly with config file
firecracker --config-file dev/firecracker-vm.json
```

**Security Note**: The initramfs approach provides better TCB security as the entire filesystem is loaded into memory and cannot be modified at runtime.

## VM Console Access

Once the VM boots, you'll see:
```
TDX Verification Service Ready
/ #
```

**Note**: The console is accessible through the Firecracker process. Use `Ctrl+A, X` to exit the VM console.

## Generate and Test Attestation

Inside the VM, the verification binary is available at `/bin/verification`:

```bash
# Check available commands
/bin/verification --help

# Generate default verification config
/bin/verification generate-config -o /tmp/verification-config.json

# View the generated config
cat /tmp/verification-config.json

# Test verification with sample data
/bin/verification verify --help
```

## Test Verification (Host Side)

From the host OS, prepare test data:

```bash
# Copy sample attestation to test with
cp dev/sample-attestation.json /tmp/test-attestation.json

# Edit the sample with real attestation data
# (Replace base64 placeholders with actual TDX quote data)
```

## File Transfer to VM

Since the VM uses an initramfs (in-memory filesystem), files must be embedded at build time or transferred via alternative methods:

### Option 1: Embed Files at Build Time (Recommended for TCB)
Modify `nix/v0.1.0-tdx.nix` to include test files in the initramfs:

```nix
# Add to the contents array in the initramfs section
{
  object = pkgs.writeText "sample-attestation.json" (builtins.readFile ../dev/sample-attestation.json);
  symlink = "/tmp/sample-attestation.json";
}
```

### Option 2: Use Firecracker vsock (Advanced)
Configure vsock communication for file transfer (requires additional setup).

### Option 3: Network Setup (Not Recommended for TCB)
Add network configuration to enable file transfer, but this increases the attack surface.

## Run Verification

Inside the VM:

```bash
# Verify attestation with default config
/bin/verification verify -a /tmp/test-attestation.json

# Verify with custom config
/bin/verification verify -a /tmp/test-attestation.json -c /tmp/verification-config.json

# Enable verbose logging
/bin/verification -v verify -a /tmp/test-attestation.json
```

## Expected Output

Successful verification:
```
=== Verification Result ===
Verified: true
TCB Status: UpToDate
Quote Verification: Success
Collateral Expiration: Valid
Verified At: 2024-01-01T12:00:00Z

=== JSON Output ===
{
  "verified": true,
  "tcb_status": "UpToDate",
  "quote_verification_result": "Success",
  "collateral_expiration_status": "Valid",
  "verified_at": "2024-01-01T12:00:00Z",
  "advisory_ids": []
}
```

Failed verification:
```
=== Verification Result ===
Verified: false
Error: Invalid quote signature
TCB Status: OutOfDate
Quote Verification: Failed
```

## TDX Device Testing

Check TDX guest device availability:

```bash
# Inside VM - check for TDX device
ls -la /dev/tdx_guest

# Test device access
echo "test" > /dev/tdx_guest 2>&1 || echo "TDX device not functional"
```

## Cleanup

```bash
# Stop firecracker (if running as daemon)
pkill firecracker

# Clean up socket
rm -f /tmp/firecracker.socket

# Clean up logs
rm -f firecracker.log

# Clean up nix build results
rm -f result
```

## Troubleshooting

### VM Won't Boot
- **Kernel format**: Ensure using `vmlinux` (uncompressed ELF) not `bzImage`
- **File paths**: Verify `result/vmlinux` and `result/rootfs.img` exist after nix build
- **Firecracker version**: Requires Firecracker v1.0+ for proper initramfs support
- **Logs**: Check `firecracker.log` for detailed error messages

### Verification Binary Not Found
- **Build verification**: Ensure `nix-build nix/v0.1.0-tdx.nix` completed successfully
- **Binary location**: Check `/bin/verification` exists in VM with `ls -la /bin/`
- **Initramfs contents**: Verify binary was included in initramfs build

### TDX Device Missing
- **Expected behavior**: VM shows "TDX guest device not found - running in simulation mode"
- **Hardware requirement**: Real TDX requires 5th gen Intel Xeon with TDX enabled in BIOS
- **Simulation mode**: Verification will run in simulation mode on non-TDX hardware

### File Transfer Issues
- **Initramfs limitation**: Files cannot be written to initramfs after boot
- **Solution**: Embed files at build time or use alternative transfer methods
- **TCB consideration**: Avoid network-based file transfer to maintain minimal attack surface

### Performance Issues
- **Memory**: Increase `mem_size_mib` if verification fails due to memory constraints
- **CPU**: TDX operations are CPU-intensive, ensure adequate host resources

## Real TDX Hardware Testing

For actual TDX hardware:

1. Ensure host has TDX support enabled in BIOS
2. Use TDX-capable QEMU or Firecracker on bare metal
3. Replace sample attestation with real TDX quote
4. Verify collateral certificates are current

### QEMU Alternative Launch
```bash
# Launch with QEMU if needed
qemu-system-x86_64 \
  -kernel result/bzImage \
  -initrd result/rootfs.img \
  -append "console=ttyS0 init=/init intel_iommu=on" \
  -nographic -m 512M
```

## Next Steps

- Integrate with actual TDX quote generation
- Add network configuration for remote attestation
- Implement automated test suite
- Add performance benchmarking