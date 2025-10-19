{ pkgs }:

let
  dcapVersion = "1.23";
  sdkVersion = "2.26.100.0";
  
  dcapSrc = pkgs.fetchFromGitHub {
    owner = "intel";
    repo = "SGXDataCenterAttestationPrimitives";
    rev = "DCAP_${dcapVersion}";
    fetchSubmodules = true;
    hash = "sha256-OmSm2ojfanJOekLqygxPDlVRovqF7dqiL8mQtOdbfFM=";
  };
  
  prebuiltDeps = pkgs.fetchurl {
    url = "https://download.01.org/intel-sgx/sgx-dcap/${dcapVersion}/linux/prebuilt_dcap_${dcapVersion}.tar.gz";
    hash = "sha256-RTpJQ6epoAN8YQXSJUjJQ5mPaQIiQpStTWFsnspjjDQ=";
  };
  
  sgxSdk = pkgs.stdenv.mkDerivation {
    pname = "sgx-sdk";
    version = sdkVersion;
    
    src = pkgs.fetchurl {
      url = "https://download.01.org/intel-sgx/latest/dcap-latest/linux/distro/ubuntu22.04-server/sgx_linux_x64_sdk_${sdkVersion}.bin";
      hash = "sha256-HZjxUoQ4joHtrBLeK7hz9/+9MpsbHP5UqOJvhbfLMM8=";
    };
    
    nativeBuildInputs = with pkgs; [ 
      autoPatchelfHook
      patchelf
      file
      gnugrep
      gawk
    ];
    
    buildInputs = with pkgs; [
      stdenv.cc.cc.lib
      zlib
      openssl
      protobuf
    ];
    
    dontConfigure = true;
    dontBuild = true;
    
    unpackPhase = ''
      runHook preUnpack
      OFFSET=$(grep -a "^NR_SCRIPT_LINES=" $src | cut -d= -f2)
      tail -n +$OFFSET "$src" | tar xzf -
      runHook postUnpack
    '';
    
    installPhase = ''
      runHook preInstall
      
      patchShebangs scripts/
      sed -i "s#\(SGX_PACKAGES_PATH=\).*#\1$(pwd)/install_root#" scripts/installConfig
      source scripts/installConfig
      
      mkdir -p install_root
      make install INSTALLER_FORMAT=BIN
      
      mkdir -p $out
      cp -r install_root/sgxsdk/* $out/
      
      URTS_SONAME=$(readelf -d $out/lib64/libsgx_urts.so | grep SONAME | awk '{print $5}' | tr -d '[]')
      ln -sf libsgx_urts.so $out/lib64/$URTS_SONAME
      
      find $out -type l | while IFS= read -r link; do
        target=$(readlink "$link")
        case "$target" in
          *"/tmp/nix-build"*|*"/sgxsdk/"*|*"/install_root/"*)
            rel_target=$(echo "$target" | sed -e 's|.*/sgxsdk/||' -e 's|.*/install_root/sgxsdk/||')
            if [ -n "$rel_target" ]; then
              rm "$link"
              ln -s "$out/$rel_target" "$link"
            fi
            ;;
        esac
      done
      
      cat > $out/environment <<EOF
export SGX_SDK=$out
export PATH=\$SGX_SDK/bin:\$SGX_SDK/bin/x64:\$PATH
export PKG_CONFIG_PATH=\$SGX_SDK/pkgconfig:\$PKG_CONFIG_PATH
export LD_LIBRARY_PATH=\$SGX_SDK/lib64:\$LD_LIBRARY_PATH
EOF
      
      runHook postInstall
    '';
    
    meta = with pkgs.lib; {
      description = "Intel SGX SDK";
      homepage = "https://github.com/intel/linux-sgx";
      license = licenses.bsd3;
      platforms = [ "x86_64-linux" ];
    };
  };

in pkgs.stdenv.mkDerivation {
  pname = "tdx-qgs";
  version = dcapVersion;
  
  src = dcapSrc;
  
  nativeBuildInputs = with pkgs; [
    pkg-config
    autoPatchelfHook
    makeWrapper
    python3
    which
  ];
  
  buildInputs = with pkgs; [
    openssl
    boost183
    protobuf
    curl
    sgxSdk
  ];
  
  postUnpack = ''
    tar -xzf ${prebuiltDeps} -C source/QuoteGeneration/
    ln -s QuoteGeneration/prebuilt source/prebuilt
  '';
  
  preConfigure = ''
    export SGX_SDK=${sgxSdk}
    export PATH=$SGX_SDK/bin:$SGX_SDK/bin/x64:$PATH
    source $SGX_SDK/environment
    
    export NIX_CFLAGS_COMPILE="$NIX_CFLAGS_COMPILE -Wno-error=missing-include-dirs"
    
    cd QuoteGeneration
    
    if [ ! -d prebuilt ]; then
      echo "ERROR: prebuilt/ directory not found"
      exit 1
    fi
  '';
  
  buildPhase = ''
    runHook preBuild
    
    echo "Building QPL (Quote Provider Library)..."
    make -C qcnl/linux -j$NIX_BUILD_CORES SGX_SDK=${sgxSdk}
    make -C qpl/linux -j$NIX_BUILD_CORES SGX_SDK=${sgxSdk}
    
    echo "Building QGS daemon..."
    make -C quote_wrapper/qgs -j$NIX_BUILD_CORES qgs SGX_SDK=${sgxSdk}
    
    runHook postBuild
  '';
  
  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/{bin,lib,etc,share/doc/tdx-qgs}
    
    install -Dm755 quote_wrapper/qgs/qgs $out/bin/qgs
    
    if [ -d build/linux ]; then
      echo "Installing DCAP libraries..."
      find build/linux -name "*.so*" -type f -exec cp -v {} $out/lib/ \;
      
      cd $out/lib
      for lib in *.so.*.*.*; do
        if [ -f "$lib" ]; then
          base=$(echo "$lib" | sed 's/\(\.so\.[0-9]*\)\..*/\1/')
          [ ! -e "$base" ] && ln -sv "$lib" "$base"
          
          soname=$(echo "$base" | sed 's/\.so\..*/\.so/')
          [ ! -e "$soname" ] && ln -sv "$base" "$soname"
        fi
      done
      cd -
    fi
    
    [ -f quote_wrapper/qgs/qgs.conf ] && install -Dm644 quote_wrapper/qgs/qgs.conf $out/etc/qgs.conf || true
    
    cat > $out/etc/sgx_default_qcnl.conf <<'EOF'
PCCS_URL=https://api.trustedservices.intel.com/sgx/certification/v4/
USE_SECURE_CERT=TRUE
LOCAL_PCK_URL=https://api.trustedservices.intel.com/sgx/certification/v4/
RETRY_TIMES=6
RETRY_DELAY=10
EOF
    
    cat > $out/share/doc/tdx-qgs/README.md <<'EOF'
# TDX Quote Generation Service (QGS) with DCAP QPL

This package provides:
- TDX QGS daemon (qgs)
- Intel DCAP Quote Provider Library (libdcap_quoteprov.so)
- Quote Collateral Network Library (libsgx_default_qcnl_wrapper.so)

## Configuration

QPL is configured via /etc/sgx_default_qcnl.conf (default: Intel PCS).

## Testing

In TDX guest VM:
```bash
cd /sys/kernel/config/tsm/report
mkdir test && cd test
dd if=/dev/zero of=inblob bs=64 count=1
cat generation  # Should show 1 (success)
ls -lh outblob  # Should be 4-8KB
```
EOF
    
    wrapProgram $out/bin/qgs \
      --prefix LD_LIBRARY_PATH : "$out/lib:${sgxSdk}/lib64:${pkgs.lib.makeLibraryPath [ pkgs.openssl pkgs.boost183 pkgs.protobuf pkgs.curl ]}" \
      --set SGX_SDK "${sgxSdk}"
    
    runHook postInstall
  '';
  
  meta = with pkgs.lib; {
    description = "Intel TDX Quote Generation Service with DCAP Quote Provider Library";
    homepage = "https://github.com/intel/SGXDataCenterAttestationPrimitives";
    license = licenses.bsd3;
    platforms = [ "x86_64-linux" ];
  };
}
