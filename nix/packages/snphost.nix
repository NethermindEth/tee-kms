# snphost - AMD SEV-SNP Host Management Tool
#
# Manages SEV-SNP platform attestation certificates (VCEK) from the AMD Key
# Distribution Service (KDS). Required for guests to verify attestation reports.
#
# Commands:
#   snphost ok              - Verify platform is in valid SNP state
#   snphost fetch ca pem    - Download ARK/ASK certificate chain
#   snphost fetch vek pem   - Download VCEK certificate for current TCB
#   snphost verify          - Verify certificate chain integrity
#   snphost import          - Generate GHCB certificate blob for QEMU
#
# Source: https://github.com/virtee/snphost

{ lib
, rustPlatform
, fetchFromGitHub
, pkg-config
, openssl
}:

rustPlatform.buildRustPackage rec {
  pname = "snphost";
  version = "0.5.0";

  src = fetchFromGitHub {
    owner = "virtee";
    repo = "snphost";
    rev = "v${version}";
    hash = "sha256-GaeNoLx/fV/NNUS2b2auGvylhW6MOFp98Xi0sdDV3VM=";
  };

  # Use cargoLock for reproducible builds
  cargoLock = {
    lockFile = ./snphost-cargo.lock;
  };

  nativeBuildInputs = [
    pkg-config
  ];

  buildInputs = [
    openssl
  ];

  # snphost requires /dev/sev access for some operations
  # Those will fail during build, but the binary will work at runtime
  doCheck = false;

  meta = with lib; {
    description = "AMD SEV-SNP host platform management tool";
    longDescription = ''
      snphost manages the AMD SEV-SNP platform attestation infrastructure.
      It fetches and caches VCEK certificates from AMD's Key Distribution
      Service, which are required for guests to verify attestation reports.

      Key operations:
      - Fetch ARK/ASK/VCEK certificate chain from AMD KDS
      - Generate GHCB certificate blob for QEMU sev-snp-certs parameter
      - Verify certificate chain integrity
      - Check platform SNP status
    '';
    homepage = "https://github.com/virtee/snphost";
    license = licenses.asl20;
    platforms = [ "x86_64-linux" ];
    mainProgram = "snphost";
  };
}
