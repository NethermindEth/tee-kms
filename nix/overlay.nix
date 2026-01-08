# Provides packages for both Intel TDX and AMD SEV-SNP confidential computing hosts.

final: prev:

let
  sgxPackages = final.callPackage ./packages/sgx { };
in
{
  # === Intel SGX/TDX Packages ===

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

  # === IGVM Library (required for QEMU IGVM support) ===

  libigvm = final.callPackage ./packages/igvm.nix { };

  # Single QEMU package with full confidential computing support (TDX + SEV-SNP + IGVM)
  qemu-coco = final.callPackage ./packages/qemu.nix { };

  # === AMD SEV-SNP Utilities ===

  snphost = final.callPackage ./packages/snphost.nix { };

  # === Intel SGX/TDX Utilities ===

  trustauthority-cli = prev.callPackage ./packages/trustauthority-cli.nix { };
}
