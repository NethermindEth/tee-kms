{ stdenv
, lib
, autoPatchelfHook
, dpkg
, makeWrapper
, curl
, libsgx-ra-uefi
, libsgx-ra-network
, sgxDebianRepo
}:

stdenv.mkDerivation rec {
  pname = "sgx-ra-service";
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
    libsgx-ra-uefi
    libsgx-ra-network
  ];

  unpackPhase = ''
    runHook preUnpack
    
    tar -xzf $src
    dpkg-deb -x sgx_debian_local_repo/pool/main/s/sgx-ra-service/sgx-ra-service_${version}-noble1_amd64.deb unpacked
    
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/bin
    mkdir -p $out/etc
    mkdir -p $out/share/systemd/system
    
    # Copy binaries from /opt/intel/sgx-ra-service/
    cp unpacked/opt/intel/sgx-ra-service/mpa_manage $out/bin/
    cp unpacked/opt/intel/sgx-ra-service/mpa_registration $out/bin/
    
    # Copy configuration template
    if [ -f unpacked/etc/mpa_registration.conf ]; then
      cp unpacked/etc/mpa_registration.conf $out/etc/
    fi
    
    # Copy systemd service file
    if [ -f unpacked/lib/systemd/system/mpa_registration_tool.service ]; then
      cp unpacked/lib/systemd/system/mpa_registration_tool.service $out/share/systemd/system/
    fi
    
    # Wrap binaries with proper library paths
    for bin in mpa_manage mpa_registration; do
      wrapProgram $out/bin/$bin \
        --prefix LD_LIBRARY_PATH : ${lib.makeLibraryPath [
          libsgx-ra-uefi
          libsgx-ra-network
          curl
          stdenv.cc.cc.lib
        ]}
    done
    
    runHook postInstall
  '';

  meta = with lib; {
    description = "Intel SGX Multi-Package Registration Agent (MPA) for platform registration";
    longDescription = ''
      The Multi-Package Registration Agent (MPA) enables direct platform registration
      with Intel's attestation services for TDX/SGX platforms. It provides:
      - mpa_registration: daemon that registers the platform on boot
      - mpa_manage: CLI tool to check registration status and manage registration
    '';
    homepage = "https://github.com/intel/SGXDataCenterAttestationPrimitives";
    license = licenses.bsd3;
    platforms = platforms.linux;
    mainProgram = "mpa_manage";
  };
}
