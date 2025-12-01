{ stdenv
, lib
, autoPatchelfHook
, dpkg
, sgxDebianRepo
}:

stdenv.mkDerivation rec {
  pname = "libsgx-ra-network";
  version = "1.23.100.0";

  src = sgxDebianRepo;

  nativeBuildInputs = [
    autoPatchelfHook
    dpkg
  ];

  buildInputs = [
    stdenv.cc.cc.lib
  ];

  unpackPhase = ''
    runHook preUnpack
    
    tar -xzf $src
    dpkg-deb -x sgx_debian_local_repo/pool/main/libs/libsgx-ra-network/libsgx-ra-network_${version}-noble1_amd64.deb unpacked
    
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/lib
    cp -r unpacked/usr/lib/x86_64-linux-gnu/* $out/lib/
    
    runHook postInstall
  '';

  meta = with lib; {
    description = "Intel SGX Multi-Package Registration Agent Network Library";
    homepage = "https://github.com/intel/SGXDataCenterAttestationPrimitives";
    license = licenses.bsd3;
    platforms = platforms.linux;
  };
}
