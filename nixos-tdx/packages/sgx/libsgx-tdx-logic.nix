{ stdenv
, lib
, autoPatchelfHook
, dpkg
, openssl
, libsgx-pce-logic
, libsgx-urts
, sgx-enclaves
, sgxDebianRepo
}:

stdenv.mkDerivation rec {
  pname = "libsgx-tdx-logic";
  version = "1.23.100.0";

  src = sgxDebianRepo;

  nativeBuildInputs = [
    autoPatchelfHook
    dpkg
  ];

  buildInputs = [
    stdenv.cc.cc.lib
    openssl
    libsgx-pce-logic
    libsgx-urts
    sgx-enclaves
  ];

  unpackPhase = ''
    runHook preUnpack
    
    tar -xzf $src
    dpkg-deb -x sgx_debian_local_repo/pool/main/libs/libsgx-tdx-logic/libsgx-tdx-logic_${version}-noble1_amd64.deb unpacked
    
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/lib
    cp -r unpacked/usr/lib/x86_64-linux-gnu/* $out/lib/
    
    # Symlink Intel-signed enclaves into lib directory
    # The libsgx_tdx_logic.so library expects to find the signed enclaves in the same directory
    ln -s ${sgx-enclaves}/lib/libsgx_tdqe.signed.so.1 $out/lib/
    ln -s ${sgx-enclaves}/lib/libsgx_id_enclave.signed.so.1 $out/lib/
    
    # Also symlink QE3 and QVE enclaves for completeness
    # These may be needed for certain attestation flows
    ln -s ${sgx-enclaves}/lib/libsgx_qe3.signed.so.1 $out/lib/
    ln -s ${sgx-enclaves}/lib/libsgx_qve.signed.so.1 $out/lib/
    
    runHook postInstall
  '';

  meta = with lib; {
    description = "Intel TDX Logic Library";
    homepage = "https://github.com/intel/SGXDataCenterAttestationPrimitives";
    license = licenses.bsd3;
    platforms = platforms.linux;
  };
}
