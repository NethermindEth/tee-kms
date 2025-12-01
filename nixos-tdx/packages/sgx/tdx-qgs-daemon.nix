{ stdenv
, lib
, makeWrapper
, tdx-qgs
, sgx-enclaves
}:

# Wrapper package that combines Intel's prebuilt QGS daemon with enclaves and config
stdenv.mkDerivation {
  pname = "tdx-qgs-daemon";
  version = tdx-qgs.version;

  dontUnpack = true;

  nativeBuildInputs = [ makeWrapper ];

  buildInputs = [
    tdx-qgs
    sgx-enclaves
  ];

  installPhase = ''
    runHook preInstall

    mkdir -p $out/{bin,etc,share/doc/tdx-qgs}

    # Link to the QGS binary (already wrapped with proper library paths)
    ln -s ${tdx-qgs}/bin/qgs $out/bin/qgs

    # Install default QGS configuration
    cat > $out/etc/qgs.conf <<'EOF'
# TDX Quote Generation Service Configuration

# Vsock configuration
vsock_port=4050

# Logging
log_level=info
log_file=/var/log/qgs/qgs.log

# Connection settings
max_connections=100
timeout_seconds=30
EOF

    # Install default QPL configuration (used by DCAP libraries)
    cat > $out/etc/sgx_default_qcnl.conf <<'EOF'
# Intel SGX DCAP Quote Provider Library Configuration

# PCCS server URL (Intel PCS by default)
PCCS_URL=https://api.trustedservices.intel.com/sgx/certification/v4/

# Verify PCCS server certificate
USE_SECURE_CERT=TRUE

# Retry configuration
RETRY_TIMES=6
RETRY_DELAY=10

# Cache configuration (hours)
PCK_CACHE_EXPIRE_HOURS=168
EOF

    # Create comprehensive documentation
    cat > $out/share/doc/tdx-qgs/README.md <<'EOF'
# Intel TDX Quote Generation Service (QGS)

## Overview
TDX QGS is a host-side daemon that converts TDREPORTs from TDX guest VMs
into signed attestation quotes by loading Intel-signed SGX enclaves.

## Architecture

```
┌─────────────────────┐
│   TDX Guest VM      │
│   /sys/kernel/      │
│   config/tsm/       │
│   report/           │
└──────────┬──────────┘
           │ vsock (port 4050)
           ▼
┌─────────────────────┐
│   Host: QGS Daemon  │
│   ┌───────────────┐ │
│   │ TDQE Enclave  │ │  Intel-signed
│   └───────────────┘ │
│   ┌───────────────┐ │
│   │ PCE Enclave   │ │  Intel-signed
│   └───────────────┘ │
└─────────────────────┘
```

## Quote Generation Flow

1. Guest writes 64-byte nonce to `/sys/kernel/config/tsm/report/*/inblob`
2. Guest kernel executes `TDCALL[TDG.MR.REPORT]` → generates TDREPORT
3. Kernel sends TDREPORT to host QGS via vsock
4. QGS loads TDQE enclave, verifies TDREPORT MAC
5. TDQE signs TDREPORT with attestation key
6. PCE certifies attestation key with PCK certificate
7. QGS returns signed quote + certificate chain to guest
8. Guest reads quote from `/sys/kernel/config/tsm/report/*/outblob`

## Configuration

### QGS Configuration
File: `/etc/qgs.conf`
- Vsock port for guest communication
- Logging configuration
- Connection limits

### QPL Configuration
File: `/etc/sgx_default_qcnl.conf`
- PCCS server URL (default: Intel PCS)
- Certificate verification settings
- Retry and cache configuration

## Usage

### Start QGS Service
```bash
systemctl start tdx-qgs
```

### Check Status
```bash
systemctl status tdx-qgs
journalctl -u tdx-qgs -f
```

### Verify QGS is Listening
```bash
ss -lnp | grep qgs
# Should show listening on vsock port 4050
```

## Testing from Guest VM

```bash
# Create TSM report
cd /sys/kernel/config/tsm/report
mkdir test && cd test

# Write nonce
dd if=/dev/urandom bs=64 count=1 > inblob 2>/dev/null

# Check quote was generated
wc -c outblob
# Should output: 4000-8000 bytes (TDX quote with certificate chain)

# Extract quote
cat outblob > /tmp/tdx_quote.bin
hexdump -C /tmp/tdx_quote.bin | head -50
```

## Troubleshooting

### Quote Generation Fails
- **Symptom**: `cat outblob` returns "Invalid argument"
- **Cause**: QGS not running or not accessible
- **Solution**: Check `systemctl status tdx-qgs` and verify SGX devices exist

### SGX Device Not Found
- **Symptom**: QGS fails to start with SGX device error
- **Cause**: SGX not enabled in BIOS or kernel
- **Solution**: Enable SGX in BIOS, verify `/dev/sgx_enclave` exists

### PCK Certificate Retrieval Fails
- **Symptom**: Quote generation fails with cert error
- **Cause**: Network/firewall blocks Intel PCS access
- **Solution**: Check connectivity to `api.trustedservices.intel.com`

### Enclave Launch Fails
- **Symptom**: QGS logs show enclave initialization error
- **Cause**: Missing `/dev/sgx_provision` permissions
- **Solution**: Add QGS user to `sgx_prv` group

## Environment Variables

- `SGX_AESM_ADDR`: AESM socket path (default: `/var/run/aesmd/aesm.socket`)
- `QGS_LOG_LEVEL`: Logging verbosity (`error`, `warning`, `info`, `debug`)
- `LD_LIBRARY_PATH`: Must include DCAP libraries and Intel enclaves

## Requirements

- SGX-enabled CPU and BIOS
- TDX-enabled kernel (6.7+)
- `/dev/sgx_enclave` and `/dev/sgx_provision` devices
- Intel DCAP libraries
- Intel-signed enclaves (TDQE, PCE)
- Network access to Intel PCS (or local PCCS)

## References

- [Intel SGX DCAP Documentation](https://github.com/intel/SGXDataCenterAttestationPrimitives)
- [TDX Attestation Guide](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-trust-domain-extensions.html)
EOF

    runHook postInstall
  '';

  meta = with lib; {
    description = "Intel TDX Quote Generation Service for remote attestation";
    longDescription = ''
      TDX QGS is a host-side daemon that converts TDREPORTs from TDX guest
      VMs into cryptographically signed attestation quotes. It communicates
      with guest VMs over vsock and loads Intel-signed SGX enclaves (TDQE, PCE)
      to perform quote generation and attestation key certification.

      Required for TDX remote attestation workflows.
    '';
    homepage = "https://github.com/intel/SGXDataCenterAttestationPrimitives";
    license = licenses.bsd3;
    platforms = [ "x86_64-linux" ];
    maintainers = [];
    mainProgram = "qgs";
  };
}
