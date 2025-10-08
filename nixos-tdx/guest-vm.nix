{ pkgs ? import <nixpkgs> {} }:

with pkgs; let
  inherit (pkgs) applyPatches fetchpatch buildPackages;
  
  # NixOS Configuration for the TDX Guest VM
  nixosConfig = import "${pkgs.path}/nixos/lib/eval-config.nix" {
    inherit (pkgs) system;
    modules = [
      ./common.nix
      ({ config, pkgs, lib, modulesPath, ... }: {
        imports = [
          "${modulesPath}/profiles/minimal.nix"
        ];

        boot.kernelPackages = pkgs.linuxPackages_latest;
        # The default nixpkgs kernel has the following options enabled by default:
        #   CONFIG_INTEL_TDX_GUEST=y       # TDX guest support
        #   CONFIG_TDX_GUEST_DRIVER=m      # /dev/tdx_guest + TSM interface
        #
        # This is the additional config ontop of x86_64_defconfig that is added to nixpkgs latest kernel:
        # nixpkgs/pkgs/os-specific/linux/kernel/common-config.nix
        
        boot.kernelParams = [
          "console=ttyS0,115200"
          "earlyprintk=serial,ttyS0,115200"
          "debug"
          "rw"
        ];

        # Standard boot configuration
        boot.initrd.enable = true;
        boot.initrd.systemd.enable = true;
        boot.initrd.availableKernelModules = [
          "virtio_pci"
          "virtio_blk"
          "virtio_net"
          "virtio_console"
        ];
        
        # Use systemd-boot for UEFI boot
        boot.loader.grub.enable = false;
        boot.loader.systemd-boot.enable = true;
        boot.loader.timeout = 0;
        boot.loader.efi.canTouchEfiVariables = lib.mkForce false;

        # Root filesystem on disk partition 2
        fileSystems."/" = {
          device = "/dev/vda2";
          fsType = "ext4";
        };
        
        # ESP partition on partition 1
        fileSystems."/boot" = {
          device = "/dev/vda1";
          fsType = "vfat";
        };

        # System packages
        environment.systemPackages = with pkgs; [
          # Dev & Utils
          neovim
          cargo
          rustc
          gcc
          rsync
          tmux
          pkg-config
          openssl.dev

          # Perf & Monitoring
          btop
          stress-ng
          iperf3
          sysbench
          numactl
          linuxPackages_latest.perf
          fio
        ];

        # add dynamic system libs for compiling rust test quickly
        programs.nix-ld = {
          enable = true;
          libraries = with pkgs; [
            stdenv.cc.cc.lib
            zlib
            openssl.dev
            curl
            libz
            glibc
          ];
        };

        # Set PKG_CONFIG_PATH so pkg-config can find openssl.pc
        environment.variables = {
          PKG_CONFIG_PATH = lib.makeSearchPath "lib/pkgconfig" [
            pkgs.openssl.dev
          ];
        };

        # Network configuration
        networking = {
          hostName = "tdx-guest";
          useDHCP = true;
          firewall.enable = false;
        };

        # SSH access - common.nix provides base config, we just need to allow TCP forwarding
        services.openssh.settings.AllowTcpForwarding = true;

        # Minimal services
        services.getty.autologinUser = "root";
        
        # Disable unnecessary services
        documentation.enable = false;
        documentation.nixos.enable = false;
        programs.command-not-found.enable = false;
        
        systemd.services.sshd.wantedBy = lib.mkForce [ "multi-user.target" ];

        system.stateVersion = "25.05";
      })
    ];
  };

  # EDK2 TDX Firmware (keeping existing implementation)
  edk2-tdx = 
  let
    srcWithVendoring = fetchFromGitHub {
      owner = "tianocore";
      repo = "edk2";
      rev = "edk2-stable202505";
      fetchSubmodules = true;
      hash = "sha256-VuiEqVpG/k7pfy0cOC6XmY+8NBtU/OHdDB9Y52tyNe8=";
    };
  in
  stdenv.mkDerivation {
    name = "edk2-tdx-debug";

    src = applyPatches {
      name = "edk2-tdx-202505-unvendored-src";
      src = srcWithVendoring;
      
      patches = [
        (fetchpatch {
          url = "https://src.fedoraproject.org/rpms/edk2/raw/08f2354cd280b4ce5a7888aa85cf520e042955c3/f/0021-Tweak-the-tools_def-to-support-cross-compiling.patch";
          hash = "sha256-E1/fiFNVx0aB1kOej2DJ2DlBIs9tAAcxoedym2Zhjxw=";
        })
        (fetchpatch {
          name = "fix-cross-compilation-antlr-dlg.patch";
          url = "https://github.com/tianocore/edk2/commit/a34ff4a8f69a7b8a52b9b299153a8fac702c7df1.patch";
          hash = "sha256-u+niqwjuLV5tNPykW4xhb7PW2XvUmXhx5uvftG1UIbU=";
        })
      ];

      postPatch = ''
        substituteInPlace BaseTools/Conf/tools_def.template --replace-fail \
          'DEFINE CLANGPDB_WARNING_OVERRIDES    = ' \
          'DEFINE CLANGPDB_WARNING_OVERRIDES    = -Wno-unneeded-internal-declaration '
      '';
    };

    nativeBuildInputs = [ 
      python3 nasm perl bc acpica-tools
    ];
    buildInputs = [ util-linuxMinimal util-linuxMinimal.dev ];
    
    depsBuildBuild = [ buildPackages.stdenv.cc buildPackages.bash ];
    depsHostHost = [ ];
    strictDeps = true;
    
    GCC5_X64_PREFIX = stdenv.cc.targetPrefix;
    PYTHON_COMMAND = "${buildPackages.python3}/bin/python3";

    env.NIX_CFLAGS_COMPILE = 
      "-Wno-return-type" + 
      lib.optionalString (stdenv.cc.isGNU) " -Wno-error=stringop-truncation";

    hardeningDisable = [
      "format"
      "fortify"
    ];

    preConfigure = ''
      export WORKSPACE="$PWD"
      export PACKAGES_PATH="$WORKSPACE"
      export EDK_TOOLS_PATH="$WORKSPACE/BaseTools"
      
      export BUILD_CC="${buildPackages.stdenv.cc}/bin/gcc"
      export CC="${stdenv.cc}/bin/${stdenv.cc.targetPrefix}gcc"
      export CXX="${stdenv.cc}/bin/${stdenv.cc.targetPrefix}g++"
      export AR="${stdenv.cc.bintools.bintools}/bin/${stdenv.cc.targetPrefix}ar"
      export LD="${stdenv.cc.bintools.bintools}/bin/${stdenv.cc.targetPrefix}ld"
      
      if [ ! -f CryptoPkg/Library/OpensslLib/openssl/README.md ]; then
        echo "❌ OpenSSL submodule missing!"
        exit 1
      fi
      
      echo "✅ OpenSSL submodule verified"
    '';

    buildPhase = ''
      runHook preBuild
      
      make -C BaseTools \
        CC="${buildPackages.stdenv.cc}/bin/gcc" \
        CXX="${buildPackages.stdenv.cc}/bin/g++" \
        AS="${buildPackages.stdenv.cc}/bin/as" \
        AR="${buildPackages.stdenv.cc.bintools.bintools}/bin/ar" \
        LD="${buildPackages.stdenv.cc.bintools.bintools}/bin/ld" \
        -j$(nproc)
      
      for i in BaseTools/BinWrappers/PosixLike/*; do
        if [ -f "$i" ]; then
          chmod +x "$i"
          patchShebangs --build "$i"
        fi
      done
      
      patchShebangs --build BaseTools/BinPipWrappers/PosixLike/* || true
      patchShebangs --build BaseTools/Source/Python/* || true
      
      source ./edksetup.sh BaseTools
      
      echo "🔧 Building TDX Debug firmware..."
      
      build -a X64 -b DEBUG -t GCC5 -p OvmfPkg/IntelTdx/IntelTdxX64.dsc -n $(nproc) \
        -D SECURE_BOOT_ENABLE=FALSE \
        -D BUILD_SHELL=TRUE
        
      runHook postBuild
    '';

    installPhase = ''
      runHook preInstall
      
      mkdir -p $out/share/edk2-tdx/debug
      
      if [ -f Build/IntelTdx/DEBUG_GCC5/FV/OVMF.fd ]; then
        cp Build/IntelTdx/DEBUG_GCC5/FV/OVMF.fd $out/share/edk2-tdx/debug/
        echo "✅ TDX Debug firmware: $(numfmt --to=iec $(wc -c < $out/share/edk2-tdx/debug/OVMF.fd))"
      else
        echo "❌ TDX Debug firmware not found"
        exit 1
      fi
      
      runHook postInstall
    '';
    
    enableParallelBuilding = true;
    
    meta = with lib; {
      description = "EDK2 TDX Debug firmware";
      platforms = platforms.linux;
      license = licenses.bsd2;
    };
  };

  # Use NixOS's make-disk-image with GPT + ESP + systemd-boot
  diskImage = import "${pkgs.path}/nixos/lib/make-disk-image.nix" {
    inherit pkgs lib;
    config = nixosConfig.config;
    format = "raw";
    partitionTableType = "efi";
    diskSize = "auto";
    additionalSpace = "2G";
    installBootLoader = true;
    copyChannel = false;
  };

in pkgs.stdenv.mkDerivation {
  pname = "tdx-nixos-vm";
  version = "2.0.0";
  
  dontUnpack = true;
  
  installPhase = ''
    runHook preInstall
    
    mkdir -p $out
    
    cp ${edk2-tdx}/share/edk2-tdx/debug/OVMF.fd $out/OVMF_DEBUG.fd
    cp ${diskImage}/nixos.img $out/boot.img
    
    echo ""
    echo "🎉 TDX NixOS VM 🎉"
    echo ""
    echo "📦 OVMF_DEBUG.fd: $(numfmt --to=iec $(wc -c < $out/OVMF_DEBUG.fd))"
    echo "📦 boot.img: $(numfmt --to=iec $(wc -c < $out/boot.img))"
    echo ""
    
    runHook postInstall
  '';
}
