# Confidential Computing Packages Overlay
#
# Provides packages for both Intel TDX and AMD SEV-SNP confidential computing hosts.
# Usage: nixpkgs.overlays = [ (import ./nix/overlay.nix) ];

final: prev:

let
  # Import all SGX packages from consolidated definition
  sgxPackages = final.callPackage ./packages/sgx { };
in
{
  # =============================================================================
  # Intel SGX/TDX Packages
  # =============================================================================

  inherit (sgxPackages)
    sgxDebianRepo
    libsgx-enclave-common
    libsgx-urts
    libsgx-qe3-logic
    libsgx-pce-logic
    libsgx-tdx-logic
    libsgx-dcap-ql
    libsgx-dcap-default-qpl
    sgx-enclaves
    tdx-qgs
    tdx-qgs-daemon
    sgx-dcap-pccs
    libsgx-ra-uefi
    libsgx-ra-network
    sgx-ra-service
    sgx-pck-id-retrieval-tool;

  # =============================================================================
  # QEMU - Confidential Computing Build
  # =============================================================================

  # Unified QEMU with configurable confidential computing features
  qemu-coco = final.callPackage ./packages/qemu.nix {
    tdxSupport = true;
    sevSnpSupport = true;
    vfioPassthrough = true;
  };

  # Convenience aliases for specific configurations
  qemu-tdx = final.callPackage ./packages/qemu.nix {
    tdxSupport = true;
    sevSnpSupport = false;
    vfioPassthrough = true;
  };

  qemu-sev = final.callPackage ./packages/qemu.nix {
    tdxSupport = false;
    sevSnpSupport = true;
    vfioPassthrough = true;
  };

  # =============================================================================
  # AMD SEV-SNP Packages
  # =============================================================================

  snphost = final.callPackage ./packages/snphost.nix { };

  # =============================================================================
  # Other Confidential Computing Tools
  # =============================================================================

  trustauthority-cli = prev.callPackage ./packages/trustauthority-cli.nix { };
}
