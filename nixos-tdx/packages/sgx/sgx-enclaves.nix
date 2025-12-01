{ stdenv
, lib
, dpkg
, sgxDebianRepo
}:

stdenv.mkDerivation rec {
  pname = "sgx-enclaves";
  version = "1.23.100.0";
  pceVersion = "2.26.100.0";

  src = sgxDebianRepo;

  nativeBuildInputs = [ dpkg ];

  # CRITICAL: Do not modify Intel-signed enclaves
  # Changing MRENCLAVE hash would break remote attestation
  dontPatchELF = true;
  dontStrip = true;
  dontAutoPatchelf = true;

  unpackPhase = ''
    runHook preUnpack
    
    tar -xzf $src
    
    # Extract all enclave packages
    dpkg-deb -x sgx_debian_local_repo/pool/main/libs/libsgx-ae-tdqe/libsgx-ae-tdqe_${version}-noble1_amd64.deb tdqe
    dpkg-deb -x sgx_debian_local_repo/pool/main/libs/libsgx-ae-qe3/libsgx-ae-qe3_${version}-noble1_amd64.deb qe3
    dpkg-deb -x sgx_debian_local_repo/pool/main/libs/libsgx-ae-qve/libsgx-ae-qve_${version}-noble1_amd64.deb qve
    dpkg-deb -x sgx_debian_local_repo/pool/main/libs/libsgx-ae-id-enclave/libsgx-ae-id-enclave_${version}-noble1_amd64.deb id-enclave
    dpkg-deb -x sgx_debian_local_repo/pool/main/s/sgx-aesm-service/libsgx-ae-pce_${pceVersion}-noble1_amd64.deb pce
    
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/lib
    
    # Copy all signed enclaves
    cp tdqe/usr/lib/x86_64-linux-gnu/*.signed.so* $out/lib/ || true
    cp qe3/usr/lib/x86_64-linux-gnu/*.signed.so* $out/lib/ || true
    cp qve/usr/lib/x86_64-linux-gnu/*.signed.so* $out/lib/ || true
    cp id-enclave/usr/lib/x86_64-linux-gnu/*.signed.so* $out/lib/ || true
    cp pce/usr/lib/x86_64-linux-gnu/*.signed.so* $out/lib/ || true
    
    runHook postInstall
  '';

  meta = with lib; {
    description = "Intel-signed SGX/TDX enclaves (TDQE, QE3, QVE, ID, PCE)";
    homepage = "https://github.com/intel/SGXDataCenterAttestationPrimitives";
    license = licenses.unfree;  # Intel-signed binaries
    platforms = platforms.linux;
  };
}
