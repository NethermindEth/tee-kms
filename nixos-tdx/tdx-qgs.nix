{ pkgs }:

# Intel TDX Quote Generation Service (QGS) - Source Build
#
# QGS converts TDX TD Reports into Intel-signed quotes for remote attestation.
# This is a single-derivation build that compiles QGS and all its dependencies.
#
# Architecture:
#   1. Intel SGX SDK (prebuilt, patched for Nix)
#   2. Prebuilt signed enclaves (Intel signing keys required)
#   3. QGS daemon with dependencies (built from source)

let
  dcapVersion = "1.23";
  sdkVersion = "2.26.100.0";
  
  # Fetch Intel DCAP source
  dcapSrc = pkgs.fetchFromGitHub {
    owner = "intel";
    repo = "SGXDataCenterAttestationPrimitives";
    rev = "DCAP_${dcapVersion}";
    hash = "sha256-1WlJSQ7/WzsRgphBa2hU7xLd0hLWpuYCtdJerCqkCs4=";
  };
  
  # Prebuilt signed enclaves (cannot be built without Intel's signing keys)
  prebuiltEnclaves = pkgs.fetchurl {
    url = "https://download.01.org/intel-sgx/sgx-dcap/${dcapVersion}/linux/prebuilt_dcap_${dcapVersion}.tar.gz";
    hash = "sha256-RTpJQ6epoAN8YQXSJUjJQ5mPaQIiQpStTWFsnspjjDQ=";
  };
  
  # Intel SGX SDK (prebuilt binaries, patched for Nix)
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
      
      # Extract the embedded tarball from the installer
      # The installer has NR_SCRIPT_LINES variable indicating where tarball starts
      OFFSET=$(grep -a "^NR_SCRIPT_LINES=" $src | cut -d= -f2)
      echo "Extracting Intel SGX SDK from line $OFFSET..."
      tail -n +$OFFSET "$src" | tar xzf -
      
      runHook postUnpack
    '';
    
    installPhase = ''
      runHook preInstall
      
      # Patch shebangs in extracted scripts to use Nix bash
      patchShebangs scripts/
      
      # Configure installation path (installer puts everything under sgxsdk/)
      sed -i "s#\(SGX_PACKAGES_PATH=\).*#\1$(pwd)/install_root#" scripts/installConfig
      source scripts/installConfig
      
      # Run Intel's Makefile installation
      mkdir -p install_root
      make install INSTALLER_FORMAT=BIN
      
      # Move SDK contents to $out (flatten sgxsdk/ subdirectory)
      mkdir -p $out
      cp -r install_root/sgxsdk/* $out/
      
      # Create SONAME symlink for libsgx_urts.so (required by dependent libraries)
      URTS_SONAME=$(readelf -d $out/lib64/libsgx_urts.so | grep SONAME | awk '{print $5}' | tr -d '[]')
      ln -sf libsgx_urts.so $out/lib64/$URTS_SONAME
      
      # Fix symlinks pointing to build directory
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
      
      # Environment file
      cat > $out/environment <<EOF
export SGX_SDK=$out
export PATH=\$SGX_SDK/bin:\$SGX_SDK/bin/x64:\$PATH
export PKG_CONFIG_PATH=\$SGX_SDK/pkgconfig:\$PKG_CONFIG_PATH
export LD_LIBRARY_PATH=\$SGX_SDK/lib64:\$LD_LIBRARY_PATH
EOF
      
      runHook postInstall
    '';
    
    meta = with pkgs.lib; {
      description = "Intel SGX SDK (prebuilt, Nix-patched)";
      homepage = "https://github.com/intel/linux-sgx";
      license = licenses.bsd3;
      platforms = [ "x86_64-linux" ];
    };
  };

in pkgs.stdenv.mkDerivation {
  pname = "tdx-qgs";
  version = dcapVersion;
  
  src = dcapSrc;
  
  # Build from QuoteGeneration subdirectory
  sourceRoot = "source/QuoteGeneration";
  
  nativeBuildInputs = with pkgs; [
    pkg-config
    autoPatchelfHook
    makeWrapper
    python3
    which
  ];
  
  buildInputs = with pkgs; [
    openssl
    boost183  # QGS requires older Boost (boost::asio::io_service was removed in 1.87)
    protobuf
    curl
    sgxSdk
  ];
  
  postUnpack = ''
    # Extract prebuilt enclaves
    tar -xzf ${prebuiltEnclaves} -C source/QuoteGeneration/
  '';
  
  preConfigure = ''
    # Set up SGX SDK environment
    export SGX_SDK=${sgxSdk}
    export PATH=$SGX_SDK/bin:$SGX_SDK/bin/x64:$PATH
    source $SGX_SDK/environment
    
    # Verify prebuilt enclaves extracted correctly
    if [ ! -d prebuilt ]; then
      echo "ERROR: prebuilt/ directory not found"
      ls -la
      exit 1
    fi
  '';
  
  buildPhase = ''
    runHook preBuild
    
    echo "Building QGS daemon..."
    cd quote_wrapper/qgs
    make -j$NIX_BUILD_CORES qgs SGX_SDK=${sgxSdk}
    
    runHook postBuild
  '';
  
  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/{bin,lib,etc,share/doc/qgs}
    
    # Install QGS binary
    install -Dm755 qgs $out/bin/qgs
    
    # Install DCAP libraries built during QGS build
    # These are in ../../build/linux/ relative to the qgs directory
    if [ -d ../../build/linux ]; then
      echo "Installing DCAP libraries..."
      find ../../build/linux -name "*.so*" -type f -exec cp -v {} $out/lib/ \;
      
      # Create version symlinks that autoPatchelfHook expects
      cd $out/lib
      for lib in libsgx_*.so.*.*.*; do
        if [ -f "$lib" ]; then
          # Extract library name and major version
          # Example: libsgx_tdx_logic.so.1.14.110.0 -> libsgx_tdx_logic.so.1
          base=$(echo "$lib" | sed 's/\(\.so\.[0-9]*\)\..*/\1/')
          if [ ! -e "$base" ]; then
            ln -s "$lib" "$base"
          fi
        fi
      done
      cd -
    fi
    
    # Install config if it exists
    [ -f qgs.conf ] && install -Dm644 qgs.conf $out/etc/qgs.conf || true
    
    # Wrap with proper library paths (include our own lib directory)
    wrapProgram $out/bin/qgs \
      --prefix LD_LIBRARY_PATH : "$out/lib:${sgxSdk}/lib64:${pkgs.lib.makeLibraryPath [ pkgs.openssl pkgs.boost183 pkgs.protobuf pkgs.curl ]}" \
      --set SGX_SDK "${sgxSdk}"
    
    runHook postInstall
  '';
}
