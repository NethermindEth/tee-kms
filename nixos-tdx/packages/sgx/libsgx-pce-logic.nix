{ stdenv
, lib
, autoPatchelfHook
, dpkg
, openssl
, libsgx-urts
, sgx-enclaves
, sgxDebianRepo
}:

stdenv.mkDerivation rec {
  pname = "libsgx-pce-logic";
  version = "1.23.100.0";

  src = sgxDebianRepo;

  nativeBuildInputs = [
    autoPatchelfHook
    dpkg
  ];

  buildInputs = [
    stdenv.cc.cc.lib
    openssl
    libsgx-urts
    sgx-enclaves
  ];

  unpackPhase = ''
    runHook preUnpack
    
    tar -xzf $src
    dpkg-deb -x sgx_debian_local_repo/pool/main/libs/libsgx-pce-logic/libsgx-pce-logic_${version}-noble1_amd64.deb unpacked
    
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/lib
    cp -r unpacked/usr/lib/x86_64-linux-gnu/* $out/lib/
    
    # Symlink Intel-signed PCE enclave into lib directory
    # The libsgx_pce_logic.so library expects to find the signed enclave in the same directory
    ln -s ${sgx-enclaves}/lib/libsgx_pce.signed.so $out/lib/
    ln -s ${sgx-enclaves}/lib/libsgx_pce.signed.so.1 $out/lib/
    
    runHook postInstall
  '';

  meta = with lib; {
    description = "Intel SGX PCE Logic Library";
    homepage = "https://github.com/intel/SGXDataCenterAttestationPrimitives";
    license = licenses.bsd3;
    platforms = platforms.linux;
  };
}
