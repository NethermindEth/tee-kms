{ stdenv
, lib
, autoPatchelfHook
, dpkg
, openssl
, curl
, jansson
, zlib
, sgxDebianRepo
}:

stdenv.mkDerivation rec {
  pname = "libsgx-dcap-default-qpl";
  version = "1.23.100.0";

  src = sgxDebianRepo;

  nativeBuildInputs = [
    autoPatchelfHook
    dpkg
  ];

  buildInputs = [
    stdenv.cc.cc.lib
    openssl
    curl
    jansson
    zlib
  ];

  unpackPhase = ''
    runHook preUnpack
    
    tar -xzf $src
    dpkg-deb -x sgx_debian_local_repo/pool/main/libs/libsgx-dcap-default-qpl/libsgx-dcap-default-qpl_${version}-noble1_amd64.deb unpacked
    
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/lib
    cp -r unpacked/usr/lib/x86_64-linux-gnu/* $out/lib/
    
    # Copy default config if it exists
    if [ -d unpacked/etc ]; then
      mkdir -p $out/etc
      cp -r unpacked/etc/* $out/etc/
    fi
    
    runHook postInstall
  '';

  meta = with lib; {
    description = "Intel SGX DCAP Default Quote Provider Library";
    homepage = "https://github.com/intel/SGXDataCenterAttestationPrimitives";
    license = licenses.bsd3;
    platforms = platforms.linux;
  };
}
