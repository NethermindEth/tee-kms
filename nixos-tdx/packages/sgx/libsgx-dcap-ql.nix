{ stdenv
, lib
, autoPatchelfHook
, dpkg
, openssl
, protobuf
, curl
, zlib
, libsgx-qe3-logic
, libsgx-pce-logic
, sgxDebianRepo
}:

stdenv.mkDerivation rec {
  pname = "libsgx-dcap-ql";
  version = "1.23.100.0";

  src = sgxDebianRepo;

  nativeBuildInputs = [
    autoPatchelfHook
    dpkg
  ];

  buildInputs = [
    stdenv.cc.cc.lib
    openssl
    protobuf
    curl
    zlib
    libsgx-qe3-logic
    libsgx-pce-logic
  ];

  unpackPhase = ''
    runHook preUnpack
    
    tar -xzf $src
    dpkg-deb -x sgx_debian_local_repo/pool/main/libs/libsgx-dcap-ql/libsgx-dcap-ql_${version}-noble1_amd64.deb unpacked
    
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/lib
    cp -r unpacked/usr/lib/x86_64-linux-gnu/* $out/lib/
    
    runHook postInstall
  '';

  meta = with lib; {
    description = "Intel SGX DCAP Quote Library";
    homepage = "https://github.com/intel/SGXDataCenterAttestationPrimitives";
    license = licenses.bsd3;
    platforms = platforms.linux;
  };
}
