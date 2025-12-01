{ stdenv
, lib
, autoPatchelfHook
, dpkg
, protobuf
, libsgx-enclave-common
, sgxDebianRepo
}:

stdenv.mkDerivation rec {
  pname = "libsgx-urts";
  version = "2.26.100.0";

  src = sgxDebianRepo;

  nativeBuildInputs = [
    autoPatchelfHook
    dpkg
  ];

  buildInputs = [
    stdenv.cc.cc.lib
    protobuf
    libsgx-enclave-common
  ];

  unpackPhase = ''
    runHook preUnpack
    
    tar -xzf $src
    dpkg-deb -x sgx_debian_local_repo/pool/main/libs/libsgx-urts/libsgx-urts_${version}-noble1_amd64.deb unpacked
    
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/lib
    cp -r unpacked/usr/lib/x86_64-linux-gnu/* $out/lib/
    
    runHook postInstall
  '';

  meta = with lib; {
    description = "Intel SGX Untrusted Runtime System";
    homepage = "https://github.com/intel/linux-sgx";
    license = licenses.bsd3;
    platforms = platforms.linux;
  };
}
