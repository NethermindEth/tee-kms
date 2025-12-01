{ stdenv
, lib
, autoPatchelfHook
, dpkg
, makeWrapper
, curl
, openssl
, zlib
, libsgx-urts
, libsgx-ra-uefi
, sgx-enclaves
, sgxDebianRepo
}:

stdenv.mkDerivation rec {
  pname = "sgx-pck-id-retrieval-tool";
  version = "1.23.100.0";

  src = sgxDebianRepo;

  nativeBuildInputs = [
    autoPatchelfHook
    dpkg
    makeWrapper
  ];

  buildInputs = [
    stdenv.cc.cc.lib
    curl
    openssl
    zlib
    libsgx-urts
    libsgx-ra-uefi
    sgx-enclaves
  ];

  unpackPhase = ''
    runHook preUnpack
    
    tar -xzf $src
    dpkg-deb -x sgx_debian_local_repo/pool/main/s/sgx-pck-id-retrieval-tool/sgx-pck-id-retrieval-tool_${version}-noble1_amd64.deb unpacked
    
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/bin
    mkdir -p $out/etc/sgx-pck-id-retrieval-tool
    mkdir -p $out/share/doc/sgx-pck-id-retrieval-tool
    
    # Copy main binary
    cp unpacked/opt/intel/sgx-pck-id-retrieval-tool/PCKIDRetrievalTool $out/bin/
    
    # Copy configuration template
    cp unpacked/opt/intel/sgx-pck-id-retrieval-tool/network_setting.conf $out/etc/sgx-pck-id-retrieval-tool/
    
    # Copy documentation
    cp unpacked/opt/intel/sgx-pck-id-retrieval-tool/README.txt $out/share/doc/sgx-pck-id-retrieval-tool/
    cp unpacked/opt/intel/sgx-pck-id-retrieval-tool/License.txt $out/share/doc/sgx-pck-id-retrieval-tool/
    
    # Symlink Intel-signed enclaves into bin directory
    # The PCKIDRetrievalTool expects to find these enclaves in the same directory as the binary
    ln -s ${sgx-enclaves}/lib/libsgx_pce.signed.so.1 $out/bin/
    ln -s ${sgx-enclaves}/lib/libsgx_id_enclave.signed.so.1 $out/bin/
    
    # Wrap binary with proper library paths
    wrapProgram $out/bin/PCKIDRetrievalTool \
      --prefix LD_LIBRARY_PATH : ${lib.makeLibraryPath [
        libsgx-urts
        libsgx-ra-uefi
        sgx-enclaves
        curl
        openssl
        zlib
        stdenv.cc.cc.lib
      ]}
    
    runHook postInstall
  '';

  meta = with lib; {
    description = "Intel SGX PCK Certificate ID Retrieval Tool";
    longDescription = ''
      Tool to collect platform information for retrieving Platform Certification Key (PCK)
      certificates from Intel's Provisioning Certification Service (PCS).
      
      Supports two modes:
      - Enclave mode: Uses SGX enclaves to retrieve platform information securely
      - Non-enclave mode: Retrieves platform manifest for multi-package platforms
      
      Output can be saved to CSV file or uploaded directly to a cache server.
    '';
    homepage = "https://github.com/intel/SGXDataCenterAttestationPrimitives";
    license = licenses.bsd3;
    platforms = platforms.linux;
    mainProgram = "PCKIDRetrievalTool";
  };
}
