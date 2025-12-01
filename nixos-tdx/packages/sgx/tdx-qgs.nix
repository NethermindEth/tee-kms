{ stdenv
, lib
, autoPatchelfHook
, dpkg
, makeWrapper
, openssl
, protobuf
, curl
, zlib
, systemd
, boost183
, libsgx-dcap-ql
, libsgx-dcap-default-qpl
, libsgx-tdx-logic
, sgx-enclaves
, sgxDebianRepo
}:

stdenv.mkDerivation rec {
  pname = "tdx-qgs";
  version = "1.23.100.0";

  src = sgxDebianRepo;

  nativeBuildInputs = [
    autoPatchelfHook
    dpkg
    makeWrapper
  ];

  buildInputs = [
    stdenv.cc.cc.lib
    openssl
    protobuf
    curl
    zlib
    systemd
    boost183
    libsgx-dcap-ql
    libsgx-dcap-default-qpl
    libsgx-tdx-logic
    sgx-enclaves
  ];

  unpackPhase = ''
    runHook preUnpack
    
    tar -xzf $src
    dpkg-deb -x sgx_debian_local_repo/pool/main/t/tdx-qgs/tdx-qgs_${version}-noble1_amd64.deb unpacked
    
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/bin
    mkdir -p $out/lib
    mkdir -p $out/etc
    
    # Copy qgs binary from /opt/intel/tdx-qgs/
    cp unpacked/opt/intel/tdx-qgs/qgs $out/bin/
    
    # Copy configuration
    if [ -f unpacked/etc/qgs.conf ]; then
      cp unpacked/etc/qgs.conf $out/etc/
    fi
    
    # Copy any libraries
    if [ -d unpacked/usr/lib/x86_64-linux-gnu ]; then
      cp -r unpacked/usr/lib/x86_64-linux-gnu/* $out/lib/
    fi
    
    # Wrap qgs with proper library paths
    wrapProgram $out/bin/qgs \
      --prefix LD_LIBRARY_PATH : ${lib.makeLibraryPath [
        libsgx-dcap-ql
        libsgx-dcap-default-qpl
        libsgx-tdx-logic
        sgx-enclaves
        openssl
        protobuf
        curl
        zlib
        systemd
        boost183
        stdenv.cc.cc.lib
      ]}:$out/lib
    
    runHook postInstall
  '';

  meta = with lib; {
    description = "Intel TDX Quote Generation Service daemon";
    homepage = "https://github.com/intel/SGXDataCenterAttestationPrimitives";
    license = licenses.bsd3;
    platforms = platforms.linux;
    mainProgram = "qgs";
  };
}
