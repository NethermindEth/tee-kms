# NixOS TDX Configuration

NixOS configurations for Intel TDX (Trust Domain Extensions) hosts.

## Architecture

```mermaid
graph LR
    A[Guest VM] --> B[TSM configfs]
    B --> C[Vsock :4050]
    C --> D[Host QGS]
    D --> E[Intel Enclaves<br/>TDQE/PCE]
    E --> F[Signed Quote]
    D --> G[QPL]
    G --> H[Local PCCS]
    H --> I[Intel PCS]
```

**Components:**
- **TDX Host Kernel**: Initializes and manages TDX and SGX hardware. Requires Hibernation and KEXEC to be disabled.
- **TDX Guest Kernel**: Provides the `/dev/tdx_guest` device, and exposes attestation via the `/sys/kernel/config/tsm/report/` interface.
- **TDX-enabled QEMU**: Runs VM in TDX mode, handles attestation ioctls. Provides `tdx_guest` object.
- **OVMF UEFI Firmware**: Used by QEMU to launch the TDX VM. Required for verifying boot-chain integrity.
- **QGS** (Quote Generation Service [Host-OS]): Loads Intel-signed enclaves to convert TDREPORTs to signed quotes.
- **QPL** (Quote Provider Library [Host-OS]): Fetches platform certificates issued by Intel.
- **PCCS** (Platform Certificate Caching Service [Host-OS]): Local cache for Intel PCS. Provides certificate chains and collects platform data.

## Quote Generation Flow

### 1. Guest VM generates TDREPORT via TSM configfs

```bash
# In TDX Guest VM
mkdir /sys/kernel/config/tsm/report/test
dd if=/dev/urandom bs=64 count=1 of=/sys/kernel/config/tsm/report/test/inblob 2>/dev/null
cat /sys/kernel/config/tsm/report/test/generation           # 1=success, 0=failed
cat /sys/kernel/config/tsm/report/test/outblob              # 4-8KB signed quote
```

**What happens:**
- Kernel issues `TDCALL[TDG.MR.REPORT]` to TDX module, generates 1024-byte TDREPORT (measurements + user data)
- Kernel sends TDREPORT to host via vsock on port 4050 (vsock bypasses guest network stack and is sent directly to host, isolated from external network)

### 2. Host QGS converts TDREPORT to signed quote

**QGS process:**
1. Receives TDREPORT from guest via vsock
2. Loads Intel-signed enclaves
   - `libsgx_tdqe.signed.so` (TDX Quoting Enclave)
   - `libsgx_pce.signed.so` (Platform Certification Enclave)
3. TDQE calls `ENCLU[EVERIFYREPORT2]` to verify TDREPORT authenticity
4. TDQE signs TDREPORT with ECDSA attestation key
5. PCE certifies attestation key using PCK certificate (burned in CPU fuses)
6. QPL fetches PCK certificate chain from PCCS
7. Returns signed quote (4-8KB): Header(48B) + ISV Report(384B) + Signature(64B) + Auth Data(PCK chain, 2-6KB)


### 3. PCK Certificate Chain

```
Intel Root CA (embedded in verifiers)
└─ Intel SGX/TDX Platform CA
   └─ PCK Certificate (per-platform, CPU fuses)
      └─ Attestation Key Certificate (per-quote)
```

# Host-OS Installation

### Two-Stage Bootstrap

TDX kernels require two-stage install since `CONFIG_INTEL_TDX_HOST` conflicts with `CONFIG_KEXEC`. KEXEC allows hot-swapping of the system kernel, which makes OS installation safer and more deterministic.
This installation method requires DHCP networking.

```bash
# Stage 1: Bootstrap with standard kernel
nixos-anywhere --flake .#ovh-tdx-development-bootstrap root@<host-ip>

# Stage 2: Switch to TDX kernel

# Sync nixos config and secrets to host.  Create age-keys for secrets
rsync -av --exclude result --exclude '*.qcow2' --exclude flake.lock ./nixos-tdx root@<host-ip>:/root/
ssh root@<host-ip> 'cd /root/nixos-tdx && nixos-rebuild boot --flake .#ovh-tdx-development && reboot'
```

**OpenMetal servers** (bonding + VLANs):

OpenMetal servers do not support DHCP, so we need to provide the config to create the bonded network interfaces and bind the VLANs to the correct interfaces.
This also applies to the kexec nixos-installer image since it needs to be able to access the network to install the system over SSH.

```bash
nix build .#nixosConfigurations.open-metal-tdx-dev-kexec.config.system.build.kexecTarball

nixos-anywhere --flake .#open-metal-tdx-dev-bootstrap \
  --kexec ./result/tarball/nixos-kexec-installer-noninteractive-x86_64-linux.tar.gz \
  root@<host-ip>
```

### Verify TDX

```bash
# Host-OS Checks
dmesg | grep -i tdx                           # "virt/tdx: TDX module initialized"
cat /sys/module/kvm_intel/parameters/tdx      # "Y"
ls /dev/sgx*                                  # /dev/sgx_enclave, /dev/sgx_provision, /dev/sgx_vepc

# Guest-OS Checks
ls /dev/tdx_guest                             # /dev/tdx_guest
ls /sys/kernel/config/tsm/                    # /sys/kernel/config/tsm/report/
```


## Technical Details

### SGX Device Permissions

```bash
/dev/sgx_enclave    # MODE=0660, GROUP=sgx (public enclave execution)
/dev/sgx_provision  # MODE=0660, GROUP=sgx_prv (platform provisioning)
/dev/sgx_vepc       # MODE=0660, GROUP=sgx (virtual EPC, required by Hypervisor for TDX guests)
```

### RTMR Registers

- RTMR[0]: Firmware/BIOS measurements
- RTMR[1]: Bootloader + kernel
- RTMR[2]: Application code/config
- RTMR[3]: Reserved

### TCB Status

- `UpToDate`: Fully patched
- `SWHardeningNeeded`: Software mitigated
- `ConfigurationNeeded`: BIOS adjustment required
- `OutOfDate`: Old microcode/enclaves
- `Revoked`: Platform compromised


## Troubleshooting

### Quote generation fails (0xb011 NO_PLATFORM_CERT_DATA)
```bash
systemctl status qgsd pccs
cat /etc/sgx_default_qcnl.conf | grep pccs_url
ls -la /run/secrets/intel-pcs-api-key
```

### PCCS 401 Unauthorized
API key invalid/expired. Get new key from `api.portal.trustedservices.intel.com`, update with `sops`, redeploy.

### Guest VM quote generation fails
```bash
systemctl status qgsd                                      # QGS running
ss -lnp | grep 4050                                        # vsock listener
cat /sys/kernel/config/tsm/report/provider                 # "tdx_guest"
```

### Platform not registered
```bash
cat /var/log/mpa_registration.log
systemctl restart mpa-registration
```
Enable "SGX Auto MP Registration" in BIOS.

### Secrets decryption failed
```bash
ls /var/lib/sops-nix/key.txt
sops -d secrets/ovh-tdx-development.yaml
```
Verify `.sops.yaml` contains correct public key.

## References

- [Intel TDX Docs](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-trust-domain-extensions.html)
- [Intel SGX DCAP](https://github.com/intel/SGXDataCenterAttestationPrimitives)
- [Kernel TDX Guest](https://docs.kernel.org/virt/coco/tdx-guest.html)
- [Canonical TDX](https://github.com/canonical/tdx)
