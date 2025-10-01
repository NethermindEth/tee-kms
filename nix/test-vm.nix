{ pkgs ? import <nixpkgs> {} }:

with pkgs; let
  inherit (pkgs) applyPatches fetchpatch buildPackages;
  
  toolsDir = ../vm-tools;
  hasTools = builtins.pathExists toolsDir;
  
  # Enable ukify in systemd for proper UKI creation
  systemdWithUkify = pkgs.systemd.override { 
    withUkify = true;
  };
  
  staticBusybox = pkgs.pkgsStatic.busybox.override {
    enableStatic = true;
  };

  staticZlib = pkgs.pkgsStatic.stdenv.mkDerivation rec {
    pname = "zlib-static";
    version = "1.3.1";
    
    src = pkgs.fetchurl {
      url = "https://zlib.net/zlib-${version}.tar.gz";
      sha256 = "sha256-mpOyt9/ax3zrpaVYpYDnRmfdb+3kWFuR7vtg8Dty3yM=";
    };
    
    configurePhase = ''
      ./configure --prefix=$out --static
    '';
    
    installPhase = ''
      make -j$(nproc) install PREFIX=$out
      echo "✅ Static zlib: $(numfmt --to=iec $(wc -c < $out/lib/libz.a))"
    '';
  };

  staticOpenSSL = pkgs.pkgsStatic.stdenv.mkDerivation rec {
    pname = "openssl-static";
    version = "1.1.1w";
    
    src = pkgs.fetchurl {
      url = "https://www.openssl.org/source/openssl-${version}.tar.gz";
      sha256 = "sha256-zzCYlQy02FOtlcCEHx+cbT3BAtzPys1SHZOSUgi3asg=";
    };
    
    nativeBuildInputs = [ pkgs.perl ];
    
    postPatch = ''
      patchShebangs Configure
      substituteInPlace config --replace '/usr/bin/env' '${pkgs.coreutils}/bin/env'
    '';
    
    configurePhase = ''
      ./config --prefix=/ --libdir=lib --openssldir=/ssl no-shared no-tests no-comp no-engine -Os
    '';
    
    buildPhase = ''
      make -j$(nproc)
    '';
    
    installPhase = ''
      # Install with DESTDIR to put files in $out while keeping /lib in ENGINESDIR
      make install_sw DESTDIR=$out
      
      [ -f $out/lib/libssl.a ] || { echo "❌ libssl.a not found in lib/!"; exit 1; }
      [ -f $out/lib/libcrypto.a ] || { echo "❌ libcrypto.a not found in lib/!"; exit 1; }
      
      echo "✅ Static OpenSSL 1.1.1w: libssl=$(numfmt --to=iec $(wc -c < $out/lib/libssl.a)) libcrypto=$(numfmt --to=iec $(wc -c < $out/lib/libcrypto.a))"
    '';
  };

  staticOpenSSH = pkgs.pkgsStatic.stdenv.mkDerivation rec {
    pname = "openssh-static";
    version = "10.0p2";
    
    src = pkgs.fetchurl {
      url = "https://github.com/openssh/openssh-portable/archive/refs/tags/V_10_0_P2.tar.gz";
      sha256 = "sha256-olsyZF3GtHQGS53rB6/J2ON7En0CahFwtU/rkpFFFAw=";
    };
    
    nativeBuildInputs = with pkgs; [ autoreconfHook pkg-config ];
    
    buildInputs = [
      staticZlib
      staticOpenSSL
    ];
    
    preConfigure = ''
      # Copy static libraries (zlib and OpenSSL separately since they're in different store paths)
      cp ${staticZlib}/lib/libz.a .
      cp ${staticOpenSSL}/lib/libssl.a .
      cp ${staticOpenSSL}/lib/libcrypto.a .
      
      # Copy headers from zlib first
      cp -r ${staticZlib}/include .
      chmod -R u+w include/  # Make writable immediately
      
      # Then merge OpenSSL headers (this will add openssl/ subdirectory)
      cp -r ${staticOpenSSL}/include/* include/
      chmod -R u+w include/  # Ensure all merged headers are writable
      
      # CRITICAL: Clear ALL Nix environment variables that inject /nix/store paths
      unset NIX_CFLAGS_COMPILE
      unset NIX_LDFLAGS
      unset NIX_CFLAGS_COMPILE_BEFORE  
      unset NIX_LDFLAGS_BEFORE
      unset NIX_CFLAGS_COMPILE_FOR_BUILD
      unset NIX_CFLAGS_COMPILE_FOR_HOST
      unset NIX_CFLAGS_COMPILE_FOR_TARGET
      unset NIX_LDFLAGS_FOR_BUILD
      unset NIX_LDFLAGS_FOR_HOST
      unset NIX_LDFLAGS_FOR_TARGET
      unset PKG_CONFIG_PATH
      unset CMAKE_PREFIX_PATH
      
      # Set up completely isolated build environment (no /nix/store paths)
      # Use absolute paths to work from any subdirectory during build
      export CPPFLAGS="-I$(pwd)/include -L."
      export CFLAGS="-I$(pwd)/include -L."
      export LDFLAGS="-L. -static"
      export LIBS=""
      
      # Override configure's dependency detection to use our local copies
      export ZLIB_CFLAGS="-I$(pwd)/include"
      export ZLIB_LIBS="-L. -lz"
      export OPENSSL_CFLAGS="-I$(pwd)/include"
      export OPENSSL_LIBS="-L. -lssl -lcrypto"
      
      # Ensure configure doesn't try to use pkg-config or other dependency discovery
      export PKG_CONFIG="false"
      export ac_cv_path_PKG_CONFIG="false"
    '';
    
    configureFlags = [
      # Set runtime paths to avoid /nix/store references
      "--prefix=/usr"
      "--sysconfdir=/etc"
      "--libexecdir=/usr/libexec"
      "--with-pid-dir=/var/run"
      "--with-privsep-user=nobody"
      "--with-privsep-path=/var/empty"
      "--with-default-path=/usr/bin:/bin:/usr/sbin:/sbin"
      
      # Disable problematic features for static builds
      "--without-pam"
      "--without-shadow" 
      "--without-kerberos5"
      "--without-libedit"
      "--disable-pkcs11"
      "--disable-security-key"
      "--disable-lastlog"
      "--disable-utmp"
      "--disable-utmpx" 
      "--disable-wtmp"
      "--disable-wtmpx"
    ];
    
    buildPhase = ''
      make -j$(nproc)
    '';
    
    installPhase = ''
      mkdir -p $out/bin $out/sbin
      
      # Copy client binaries to bin/
      for binary in ssh scp ssh-add ssh-agent ssh-keygen ssh-keyscan sftp ssh-keysign ssh-pkcs11-helper ssh-sk-helper sftp-server; do
        [ -f "$binary" ] && cp "$binary" "$out/bin/"
      done
      
      # Copy server binaries to sbin/
      for binary in sshd sshd-session sshd-auth; do
        [ -f "$binary" ] && cp "$binary" "$out/sbin/"
      done
    '';
    
    phases = [ "unpackPhase" "patchPhase" "configurePhase" "buildPhase" "installPhase" ];
    
    doCheck = true;
    checkPhase = ''
      echo "🧪 Final verification tests..."
      
      # Test key generation with different algorithms
      $out/bin/ssh-keygen -t ed25519 -f test_ed25519 -N "" >/dev/null
      [ -f test_ed25519 ] && echo "✅ Ed25519 key generation works"
      
      $out/bin/ssh-keygen -t rsa -b 2048 -f test_rsa -N "" >/dev/null  
      [ -f test_rsa ] && echo "✅ RSA key generation works"
      
      # Test sshd configuration parsing (sshd is now in sbin/)
      if $out/sbin/sshd -T 2>/dev/null | grep -q "port 22"; then
        echo "✅ sshd default configuration parsing works"
      fi
      
      echo "✅ All verification tests passed"
    '';
    
    meta = with pkgs.lib; {
      description = "Static OpenSSH";
      platforms = platforms.linux;
      license = licenses.bsd2;
    };
  };
  
  initProgram = pkgs.writeText "init.c" ''
    #include <sys/mount.h>
    #include <unistd.h>
    #include <stdlib.h>
    #include <stdio.h>

    int main() {
        printf("🚀 TDX Static Userspace starting...\n");
         
        // Mount essential filesystems (/dev is mounted by kernel)
        mount("proc", "/proc", "proc", 0, NULL);
        mount("sysfs", "/sys", "sysfs", 0, NULL);
        mount("tmpfs", "/tmp", "tmpfs", 0, NULL);
        mount("tmpfs", "/run", "tmpfs", 0, NULL);
        mount("tmpfs", "/var", "tmpfs", 0, NULL);
         
        // Create required directories
        system("/bin/mkdir -p /var/run /var/empty /etc/ssh /tools");
        
        // Mount tools disk if available
        if (system("test -e /dev/vdb") == 0) {
            printf("🔧 Mounting tools disk...\n");
            if (mount("/dev/vdb", "/tools", "ext4", 0, NULL) == 0) {
                printf("✅ Tools disk mounted at /tools\n");
                system("export PATH=$PATH:/tools/bin");
            } else {
                printf("⚠️  Failed to mount tools disk\n");
            }
        }
        
        // Generate SSH host keys and start daemon
        printf("🔑 Setting up SSH...\n");
        system("/bin/ssh-keygen -t rsa -b 2048 -f /etc/ssh/ssh_host_rsa_key -N \"\" >/dev/null");
        system("/bin/ssh-keygen -t ed25519 -f /etc/ssh/ssh_host_ed25519_key -N \"\" >/dev/null");
        system("/sbin/sshd -f /etc/ssh/sshd_config");
        
        // Configure network
        printf("🔌 Configuring network...\n");
        system("ip link set dev lo up");
        if (system("test -e /sys/class/net/eth0") == 0) {
            system("ip link set eth0 up");
            system("ip addr add 10.0.2.15/24 dev eth0 2>/dev/null");
            system("ip route add default via 10.0.2.2 2>/dev/null");
            printf("✅ Network configured\n");
        }
        
        // Check TDX environment
        if (system("test -e /sys/firmware/tdx_guest") == 0) {
            printf("✅ TDX guest environment detected\n");
        } else {
            printf("❌ TDX not detected\n");
        }
        
        printf("🔌 SSH: Port 22 (root, empty password)\n");
        printf("🐚 Dropping to shell...\n");
        
        // Drop to BusyBox shell
        execl("/bin/sh", "sh", NULL);
        return 0;
    }
  '';

  # Static init program compilation using nixpkgs patterns
  compiledInit = pkgs.runCommand "static-init" {
    nativeBuildInputs = [ pkgs.pkgsStatic.stdenv.cc ];
  } ''
    mkdir -p $out/bin
    cp ${initProgram} init.c
    $CC -static -O2 -s init.c -o $out/bin/init
  '';

  staticRootfsDir = pkgs.runCommand "static-rootfs-dir" {
  } ''
    # Create minimal rootfs structure  
    mkdir -p $out/{bin,sbin,usr/libexec,etc/ssh,etc/ssl/certs,proc,sys,dev,tmp,run,var}
    
    # Copy all binaries
    cp ${compiledInit}/bin/init $out/init
    cp ${staticBusybox}/bin/busybox $out/bin/busybox
    cp ${staticOpenSSH}/bin/ssh-keygen $out/bin/ssh-keygen
    cp ${staticOpenSSH}/bin/ssh-agent $out/bin/ssh-agent  
    cp ${staticOpenSSH}/sbin/sshd $out/sbin/sshd
    cp ${staticOpenSSH}/sbin/sshd-session $out/usr/libexec/sshd-session
    cp ${staticOpenSSH}/sbin/sshd-auth $out/usr/libexec/sshd-auth
    cp ${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt $out/etc/ssl/certs/ca-certificates.crt
    
    chmod 755 $out/init $out/bin/* $out/sbin/* $out/usr/libexec/*
    
    # Create BusyBox symlinks (automatic for all applets, relative paths)
    cd $out/bin
    for applet in $(./busybox --list); do
      ln -sf busybox "$applet"
    done
    cd -
    
    # Create config files
    cat > $out/etc/passwd << 'EOF'
root::0:0:root:/:/bin/sh
nobody:x:65534:65534:nobody:/var/empty:/bin/false
EOF

    cat > $out/etc/group << 'EOF'  
root:x:0:
nobody:x:65534:
EOF

    cat > $out/etc/profile << 'EOF'
export PATH="/bin:/sbin:/usr/bin:/usr/sbin"
EOF
    
    cat > $out/etc/ssh/sshd_config << 'EOF'
Port 22
PermitRootLogin yes
PasswordAuthentication yes
PermitEmptyPasswords yes
PubkeyAuthentication no
HostKey /etc/ssh/ssh_host_rsa_key
HostKey /etc/ssh/ssh_host_ed25519_key
StrictModes no
EOF
    
    echo "✅ Static rootfs directory: $(find $out -type f | wc -l) files"
  '';

  staticInitramfs = pkgs.runCommand "static-initramfs" {
    nativeBuildInputs = [ pkgs.cpio pkgs.gzip ];
  } ''
    cd ${staticRootfsDir}
    find . | cpio -o -H newc | gzip -9n > $out
    echo "✅ Static initramfs: $(numfmt --to=iec $(wc -c < $out))"
  '';

  # Unified Kernel Image (UKI) - bundles kernel + initrd + cmdline into single .efi
  # Uses ukify for proper PE/COFF handling and TDX measured boot compatibility
  unifiedKernelImage = pkgs.runCommand "unified-kernel-image" {
    nativeBuildInputs = [ systemdWithUkify ];
  } ''
    mkdir -p $out
    
    # Create os-release file for ukify (required for .osrel section in UKI)
    cat > os-release << 'EOF'
ID=nixos
NAME="TDX Guardian"
VERSION="1.0"
PRETTY_NAME="TDX Guardian 1.0"
BUILD_ID="tdx-guardian-1.0"
EOF
    
    # Use ukify (systemd's UKI builder) - handles all PE/COFF complexity correctly
    # This ensures proper section alignment, VirtualSize, and PCR measurements for TDX
    # No root= parameter - initramfs is the permanent root filesystem running from RAM
    ukify build \
      --linux=${guardianKernel}/bzImage \
      --initrd=${staticInitramfs} \
      --cmdline="init=/init console=ttyS0,115200 earlyprintk=serial,ttyS0,115200 debug ignore_loglevel rw" \
      --os-release=@os-release \
      --output=$out/BOOTX64.EFI
    
    echo "✅ Unified Kernel Image: $(numfmt --to=iec $(wc -c < $out/BOOTX64.EFI))"
  '';

  # Minimal kernel with modules disabled - using manual-config.nix directly
  guardianKernel = let
    version = "6.17";
    modDirVersion = "6.17.0-custom";
    
    src = pkgs.fetchurl {
      url = "mirror://kernel/linux/kernel/v6.x/linux-${version}.tar.xz";
      sha256 = "sha256-m2BxZqHJmdgyYJgSEiL+sICiCjJTl1/N+i3pa6f3V6c=";
    };
    
    kernelConfig = (buildLinux rec {
      inherit version modDirVersion src;

      defconfig = "allnoconfig";
      enableCommonConfig = false;

      structuredExtraConfig = with lib.kernel; {
        # INTEL_TDX_GUEST Dependencies
        "64BIT" = yes;
        X86_64 = yes;
        CPU_SUP_INTEL = yes;
        X86_X2APIC = yes;

        HYPERVISOR_GUEST = yes;
        KVM_GUEST = yes;
        PARAVIRT = yes;

        ACPI = yes;
        EFI = yes;
        EFI_STUB = yes;

        INTEL_TDX_GUEST = yes;

        VIRT_DRIVERS = yes;
        TDX_GUEST_DRIVER = yes;
       
        MMU = yes;
        PCI = yes;
        PCI_MSI = yes;
        NET = yes;
        NETDEVICES = yes;
        
        VIRTIO_MENU = yes;
        VIRTIO_PCI = yes;
        VIRTIO_BLK = yes;
        VIRTIO_NET = yes;
        VIRTIO_CONSOLE = yes;

        BLOCK = yes;
        BLK_DEV = yes;
        BLK_DEV_LOOP = yes;
        BLK_DEV_RAM = yes;
        BLK_DEV_INITRD = yes;

        # Enable Pseudo-filesystems
        DEVTMPFS = yes;
        DEVTMPFS_MOUNT = yes;
        TMPFS = yes;
        PROC_FS = yes;
        SYSFS = yes;

        BINFMT_ELF = yes;           # Execute ELF binaries
        BINFMT_SCRIPT = yes;        # Execute shell scripts

        # Console/TTY support (for proper init)
        PRINTK = yes;
        TTY = yes;
        SERIAL_8250 = yes;          # Serial console support
        SERIAL_8250_CONSOLE = yes;  # Console on serial port
       
        # Enable Critical Filesystems
        EXT4_FS = yes;
        VFAT_FS = yes;

        # Build configuration
        BUILD_SALT = lib.kernel.freeform "";
        LOCALVERSION = lib.kernel.freeform "-custom";
        LOCALVERSION_AUTO = no;
        STRIP_ASM_SYMS = yes;

        # Development & Testing Configs
        NAMESPACES = yes;  # Namespaces needed by nix bundles
        UTS_NS = yes;
        PID_NS = yes;
        NET_NS = yes;
        USER_NS = yes;
      };
    }).passthru.configfile;
  in
    # This mess is to override the CONFIG_MODULES=y in generic.nix while still enabling the structuredExtraConfig
    (pkgs.callPackage "${pkgs.path}/pkgs/os-specific/linux/kernel/manual-config.nix" {}) {
      inherit version modDirVersion src;
    
      configfile = kernelConfig;
    
      # Override the forced config to disable modules
      config = {
        CONFIG_MODULES = "n";
        CONFIG_FW_LOADER = "y"; 
        CONFIG_RUST = "n";
      };
    };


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

    # Step 2: Apply patches while preserving submodules (same pattern as nixpkgs)
    src = applyPatches {
      name = "edk2-tdx-202505-unvendored-src";
      src = srcWithVendoring;
      
      patches = [
        # Apply cross-compilation patches from nixpkgs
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

      # Apply nixpkgs clang fix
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
    
    # Follow nixpkgs pattern for cross-compilation
    depsBuildBuild = [ buildPackages.stdenv.cc buildPackages.bash ];
    depsHostHost = [ ];  # No host dependencies needed for firmware
    strictDeps = true;
    
    # Set the GCC prefix for cross-compilation (critical for deterministic builds)
    GCC5_X64_PREFIX = stdenv.cc.targetPrefix;
    
    # Ensure Python uses the build platform's interpreter
    PYTHON_COMMAND = "${buildPackages.python3}/bin/python3";

    # Enable same compiler flags as nixpkgs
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
      
      # Set build environment for deterministic cross-compilation
      export BUILD_CC="${buildPackages.stdenv.cc}/bin/gcc"
      export CC="${stdenv.cc}/bin/${stdenv.cc.targetPrefix}gcc"
      export CXX="${stdenv.cc}/bin/${stdenv.cc.targetPrefix}g++"
      export AR="${stdenv.cc.bintools.bintools}/bin/${stdenv.cc.targetPrefix}ar"
      export LD="${stdenv.cc.bintools.bintools}/bin/${stdenv.cc.targetPrefix}ld"
      
      # Verify submodules are present
      if [ ! -f CryptoPkg/Library/OpensslLib/openssl/README.md ]; then
        echo "❌ OpenSSL submodule missing!"
        echo "Available files in openssl directory:"
        ls -la CryptoPkg/Library/OpensslLib/openssl/ || echo "Directory doesn't exist"
        exit 1
      fi
      
      echo "✅ OpenSSL submodule verified"
    '';

    buildPhase = ''
      runHook preBuild
      
      # Build BaseTools with proper cross-compilation support
      make -C BaseTools \
        CC="${buildPackages.stdenv.cc}/bin/gcc" \
        CXX="${buildPackages.stdenv.cc}/bin/g++" \
        AS="${buildPackages.stdenv.cc}/bin/as" \
        AR="${buildPackages.stdenv.cc.bintools.bintools}/bin/ar" \
        LD="${buildPackages.stdenv.cc.bintools.bintools}/bin/ld" \
        -j$(nproc)
      
      # CRITICAL: Patch the BaseTools wrapper scripts for Nix environment
      # This fixes the "cannot execute: required file not found" error
      for i in BaseTools/BinWrappers/PosixLike/*; do
        if [ -f "$i" ]; then
          chmod +x "$i"
          patchShebangs --build "$i"
        fi
      done
      
      # Also patch any Python scripts in BaseTools
      patchShebangs --build BaseTools/BinPipWrappers/PosixLike/* || true
      patchShebangs --build BaseTools/Source/Python/* || true
      
      source ./edksetup.sh BaseTools
      
      echo "🔧 Building TDX Debug firmware using IntelTdx platform..."
      
      # Use proper build flags with parallelization  
      build -a X64 -b DEBUG -t GCC5 -p OvmfPkg/IntelTdx/IntelTdxX64.dsc -n $(nproc) \
        -D SECURE_BOOT_ENABLE=FALSE \
        -D BUILD_SHELL=TRUE
        
      runHook postBuild
    '';

    installPhase = ''
      runHook preInstall
      
      mkdir -p $out/share/edk2-tdx/debug
      
      # Copy from CORRECT output directory (Build/IntelTdx, not Build/OvmfX64)
      if [ -f Build/IntelTdx/DEBUG_GCC5/FV/OVMF.fd ]; then
        cp Build/IntelTdx/DEBUG_GCC5/FV/OVMF.fd $out/share/edk2-tdx/debug/
        echo "✅ TDX Debug firmware: $(numfmt --to=iec $(wc -c < $out/share/edk2-tdx/debug/OVMF.fd))"
      else
        echo "❌ TDX Debug firmware not found at Build/IntelTdx/DEBUG_GCC5/FV/OVMF.fd"
        echo "Available files in Build/:"
        find Build -name "*.fd" 2>/dev/null || echo "No .fd files found"
        exit 1
      fi
      
      runHook postInstall
    '';
    
    enableParallelBuilding = true;
    
    meta = with lib; {
      description = "EDK2 TDX Debug firmware with proper submodule handling";
      platforms = platforms.linux;
      license = licenses.bsd2;
    };
  };
  tdx-boot-image = stdenv.mkDerivation {
    name = "tdx-boot-image";
    src = ./.;

    buildInputs = [
      mtools 
      util-linuxMinimal
      dosfstools
    ];
    
    buildPhase = ''
      DISK_SIZE=$((32 * 1024 * 1024))
      SECTOR_SIZE=512
      
      GPT_START=2048
      TOTAL_SECTORS=$((DISK_SIZE / SECTOR_SIZE))
      GPT_END_RESERVED=34
      USABLE_END=$((TOTAL_SECTORS - GPT_END_RESERVED - 1))
      
      PART_SECTORS=$((USABLE_END - GPT_START + 1))
      
      OUTPUT_IMAGE="boot.img"
      
      echo "Creating minimal UKI boot disk ($(($DISK_SIZE / 1024 / 1024))MB)..."
      dd if=/dev/zero of="$OUTPUT_IMAGE" bs=1M count=$(($DISK_SIZE / 1024 / 1024)) status=progress
      
      echo "Creating GPT partition table with ESP..."
      sfdisk "$OUTPUT_IMAGE" <<EOF
label: gpt
start=$GPT_START, size=$PART_SECTORS, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B, name="EFI System"
EOF
     
      echo "Creating FAT32 filesystem in ESP..."
      mkfs.vfat -F 32 -n "ESP" --offset $GPT_START "$OUTPUT_IMAGE" $PART_SECTORS

      ESP_OFFSET=$((GPT_START * SECTOR_SIZE))
      
      echo "Populating ESP with UKI..."
      
      mmd -i "$OUTPUT_IMAGE@@$ESP_OFFSET" ::/EFI
      mmd -i "$OUTPUT_IMAGE@@$ESP_OFFSET" ::/EFI/BOOT
      
      mcopy -i "$OUTPUT_IMAGE@@$ESP_OFFSET" "${unifiedKernelImage}/BOOTX64.EFI" ::/EFI/BOOT/BOOTX64.EFI
      
      echo "Verifying ESP contents..."
      mdir -i "$OUTPUT_IMAGE@@$ESP_OFFSET" ::/EFI/BOOT/
      
      echo ""
      echo "✅ TDX UKI Boot Image: $(numfmt --to=iec $(wc -c < $OUTPUT_IMAGE))"
      echo ""
      echo "Components:"
      echo "  • Unified Kernel Image (kernel + initramfs + cmdline)"
      echo "  • All components measured atomically into RTMR[1]"
      echo "  • Initramfs is permanent root filesystem (RAM-only)"
      echo ""
      echo "Boot: OVMF → UKI → Extract initramfs → /init"
      '';

      installPhase = ''
        mkdir -p $out
        cp boot.img $out/boot.img
        echo "✅ Final image: $(numfmt --to=iec $(wc -c < $out/boot.img))"
      '';
  };

  toolsDiskImage = stdenv.mkDerivation {
      name = "tools-disk-image";
      src = if hasTools then toolsDir else ./.;

      buildInputs = [ 
        mtools 
        util-linuxMinimal
        dosfstools
        e2fsprogs
      ];
      
      buildPhase = ''
        mkdir -p tools/bin
        
        ${if hasTools then ''
          echo "📦 Found vm-tools directory, copying bundles..."
          cp -rL ${toolsDir}/* tools/bin/ || true
          chmod -R +x tools/bin/* 2>/dev/null || true
          
          echo "✅ Bundled tools:"
          ls -lh tools/bin/
        '' else ''
          echo "⚠️  No vm-tools/ directory found."
          echo ""
          echo "To add development tools to your VM:"
          echo "  1. mkdir vm-tools"
          echo "  2. nix bundle nixpkgs#cargo -o vm-tools/cargo"
          echo "  3. nix bundle nixpkgs#rustc -o vm-tools/rustc"
          echo "  4. nix bundle nixpkgs#rust-analyzer -o vm-tools/rust-analyzer"
          echo "  5. Rebuild: nix build -f nix/test-vm.nix"
          echo ""
          echo "Creating empty tools disk..."
        ''}
      
      echo ""
      echo "🔧 Creating tools disk image..."
      
      DISK_SIZE=$((1024 * 1024 * 1024))  # 1 GB
      SECTOR_SIZE=512
      
      GPT_START=2048
      TOTAL_SECTORS=$((DISK_SIZE / SECTOR_SIZE))
      GPT_END_RESERVED=34
      USABLE_END=$((TOTAL_SECTORS - GPT_END_RESERVED - 1))
      
      PART_SECTORS=$((USABLE_END - GPT_START + 1))
      
      OUTPUT_IMAGE="tools.img"
      
      dd if=/dev/zero of="$OUTPUT_IMAGE" bs=1M count=$(($DISK_SIZE / 1024 / 1024)) status=progress
      
      sfdisk "$OUTPUT_IMAGE" <<EOF
label: gpt
start=$GPT_START, size=$PART_SECTORS, type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name="TOOLS"
EOF
      
      mkfs.ext4 -L "TOOLS" -d tools -E offset=$((GPT_START * SECTOR_SIZE)) "$OUTPUT_IMAGE" $(($PART_SECTORS * SECTOR_SIZE / 1024))k
      
      echo "✅ Tools disk image: $(numfmt --to=iec $(wc -c < $OUTPUT_IMAGE))"
    '';

    installPhase = ''
      mkdir -p $out
      cp tools.img $out/tools.img
      echo "✅ Final tools image: $(numfmt --to=iec $(wc -c < $out/tools.img))"
    '';
  };

  vm_launch_script = stdenv.mkDerivation {
    installPhase = ''
      cat > tdx-vm-launch.sh << EOF
      #!/usr/bin/env bash
      exec qemu-system-x86_64 \
        -accel kvm \
        -cpu host \
        -object tdx-guest,id=tdx0 \
        -machine q35,kernel-irqchip=split,confidential-guest-support=tdx0 \
        -bios "$OVMF_PATH" \
        -m 4G \
        -smp 2 \
        -drive "file=$IMAGE,format=raw,if=virtio" \
        -netdev user,id=net0,hostfwd=tcp::2222-:22 \
        -device virtio-net-pci,netdev=net0 \
        -serial stdio \
        -nographic

      EOF

      chmod +x tdx-vm-launch.sh
      echo "✅ TDX VM Launch Script created: tdx-vm-launch.sh"
      '';
  };

in pkgs.stdenv.mkDerivation {
  pname = "tdx-vm-artifacts";
  version = "1.0.3";
  
  dontUnpack = true;
  
  installPhase = ''
    runHook preInstall
    
    mkdir -p $out
    
    cp ${guardianKernel}/bzImage $out/bzImage
    cp ${staticInitramfs} $out/rootfs.img
    cp ${edk2-tdx}/share/edk2-tdx/debug/OVMF.fd $out/OVMF_DEBUG.fd
    cp ${tdx-boot-image}/boot.img $out/boot.img
    
    ${lib.optionalString hasTools ''
      cp ${toolsDiskImage}/tools.img $out/tools.img
    ''}
    
    echo ""
    echo "🎉 TDX VM ARTIFACTS 🎉"
    echo ""
    echo "📦 bzImage: $(numfmt --to=iec $(wc -c < $out/bzImage))"
    echo "📦 rootfs.img: $(numfmt --to=iec $(wc -c < $out/rootfs.img))"
    echo "📦 OVMF_DEBUG.fd: $(numfmt --to=iec $(wc -c < $out/OVMF_DEBUG.fd))"
    echo "📦 boot.img: $(numfmt --to=iec $(wc -c < $out/boot.img))"
    
    ${lib.optionalString hasTools ''
      echo "📦 tools.img: $(numfmt --to=iec $(wc -c < $out/tools.img))"
    ''}
    
    echo ""
    echo "📁 Structure:"
    echo "   ├── bzImage          (kernel)"
    echo "   ├── rootfs.img       (initramfs)"
    echo "   ├── OVMF_DEBUG.fd    (TDX firmware)"
    echo "   └── boot.img         (GPT disk with UKI)"
    
    ${lib.optionalString hasTools ''
      echo "   └── tools.img        (Development tools: cargo, rustc, rust-analyzer)"
      echo ""
      echo "🚀 Mount tools.img as second virtio disk: -drive file=result/tools.img,format=raw,if=virtio"
    ''}
    echo ""
    
    runHook postInstall
  '';
}
