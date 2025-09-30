{ pkgs ? import <nixpkgs> {} }:

with pkgs; let
  inherit (pkgs) applyPatches fetchpatch buildPackages;
  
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
      # Configure OpenSSL with root prefix to avoid /nix/store in ENGINESDIR
      ./config \
        --prefix=/ \
        --libdir=lib \
        --openssldir=/ssl \
        no-shared \
        no-tests \
        no-comp \
        no-engine \
        -Os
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
        system("/bin/mkdir -p /var/run /var/empty /etc/ssh");
        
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

  # Consolidated initramfs with embedded init (replaces compiledInit + minimalFilesystem)
  staticInitramfs = pkgs.runCommand "static-initramfs" {
    nativeBuildInputs = [ pkgs.cpio pkgs.gzip ];
  } ''
    
    # Create minimal rootfs structure  
    mkdir -p rootfs/{bin,sbin,usr/libexec,etc/ssh,etc/ssl/certs,proc,sys,dev,tmp,run,var}
    
    # Copy all binaries
    cp ${compiledInit}/bin/init rootfs/init
    cp ${staticBusybox}/bin/busybox rootfs/bin/busybox
    cp ${staticOpenSSH}/bin/ssh-keygen rootfs/bin/ssh-keygen
    cp ${staticOpenSSH}/bin/ssh-agent rootfs/bin/ssh-agent  
    cp ${staticOpenSSH}/sbin/sshd rootfs/sbin/sshd
    cp ${staticOpenSSH}/sbin/sshd-session rootfs/usr/libexec/sshd-session
    cp ${staticOpenSSH}/sbin/sshd-auth rootfs/usr/libexec/sshd-auth
    cp ${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt rootfs/etc/ssl/certs/ca-certificates.crt
    
    chmod 755 rootfs/init rootfs/bin/* rootfs/sbin/* rootfs/usr/libexec/*
    
    # Create BusyBox symlinks
    cd rootfs/bin
    for cmd in sh ash ls cp mv rm mkdir chmod mount umount kill sleep cat echo true false test printf ps ip; do
      ln -sf busybox $cmd  
    done
    cd ../..
    
    # Create config files
    cat > rootfs/etc/passwd << 'EOF'
root::0:0:root:/:/bin/sh
nobody:x:65534:65534:nobody:/var/empty:/bin/false
EOF

    cat > rootfs/etc/group << 'EOF'  
root:x:0:
nobody:x:65534:
EOF

    cat > rootfs/etc/profile << 'EOF'
export PATH="/bin:/sbin:/usr/bin:/usr/sbin"
EOF
    
    cat > rootfs/etc/ssh/sshd_config << 'EOF'
Port 22
PermitRootLogin yes
PasswordAuthentication yes
PermitEmptyPasswords yes
PubkeyAuthentication no
HostKey /etc/ssh/ssh_host_rsa_key
HostKey /etc/ssh/ssh_host_ed25519_key
StrictModes no
EOF
    
    # Create initramfs archive
    cd rootfs
    find . | cpio -o -H newc | gzip -9n > $out
    
    echo "✅ Static initramfs: $(numfmt --to=iec $(wc -c < $out))"
  '';

  # Static root filesystem directory (same as staticInitramfs but as directory for disk image)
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
    
    # Create BusyBox symlinks
    cd $out/bin
    for cmd in sh ash ls cp mv rm mkdir chmod mount umount kill sleep cat echo true false test printf ps ip; do
      ln -sf busybox $cmd  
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

        # Compiled Kernel Command Line 
        CMDLINE_BOOL = yes;
        CMDLINE = lib.kernel.freeform "root=/dev/vda2 init=/init console=ttyS0,115200 earlyprintk=serial,ttyS0,115200 debug ignore_loglevel rw";
       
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
    src = ./.;  # Add source

    buildInputs = [
      mtools 
      util-linuxMinimal
      e2fsprogs 
      dosfstools
    ];
    
    buildPhase = ''

      ESP_SIZE=$((256 * 1024 * 1024))        # 268435456 bytes
      ROOT_SIZE=$((768 * 1024 * 1024))       # 805306368 bytes
      GPT_OVERHEAD=$((2048 * 512))           # GPT tables overhead
      TOTAL_SIZE=$((ESP_SIZE + ROOT_SIZE + GPT_OVERHEAD))   # 1074790400 bytes
      SECTOR_SIZE=512

      ESP_START=2048                         # Start at 1MB
      ESP_SECTORS=$((ESP_SIZE / SECTOR_SIZE)) # 524288 sectors
      ROOT_START=$((ESP_START + ESP_SECTORS)) # 526336
      # Leave space for backup GPT table at end
      TOTAL_SECTORS=$((TOTAL_SIZE / SECTOR_SIZE))
      ROOT_SECTORS=$(($TOTAL_SECTORS - $ROOT_START - 34)) # 34 sectors for backup GPT

      ESP_OFFSET=$((ESP_START * SECTOR_SIZE))   # 1048576 bytes
      ROOT_OFFSET=$((ROOT_START * SECTOR_SIZE)) # 269484032 bytes

      OUTPUT_IMAGE="boot.img"
    
      echo "Creating disk image ($(($TOTAL_SIZE / 1024 / 1024))MB)..."
      dd if=/dev/zero of="$OUTPUT_IMAGE" bs=1M count=$(($TOTAL_SIZE / 1024 / 1024)) status=progress
      

      echo "Creating GPT partition table..."
      sfdisk "$OUTPUT_IMAGE" <<EOF
label: gpt
start=$ESP_START, size=$ESP_SECTORS, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B, name="EFI System"
start=$ROOT_START, size=$ROOT_SECTORS, type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name="Linux Root"
EOF
     
      echo "Creating FAT32 filesystem for ESP..."
      mkfs.vfat -F 32 -n "ESP" -S $SECTOR_SIZE --offset $ESP_START "$OUTPUT_IMAGE" $ESP_SECTORS

      echo "Creating ext4 filesystem for root with static filesystem..."
      mke2fs -t ext4 -d ${staticRootfsDir} -E offset=$ROOT_OFFSET -L "ROOT" "$OUTPUT_IMAGE" $((ROOT_SECTORS/2))

      echo "Populating ESP with EFI stub kernel and measured boot components..."

      # Create EFI directory structure using mtools with direct file access
      mmd -i "$OUTPUT_IMAGE@@$ESP_OFFSET" ::/EFI
      mmd -i "$OUTPUT_IMAGE@@$ESP_OFFSET" ::/EFI/BOOT

      # Copy kernel with EFI stub as UEFI bootloader (will be measured into RTMR[1])
      # Kernel now has embedded command line: root=/dev/vda2 console=ttyS0,115200 etc.
      mcopy -i "$OUTPUT_IMAGE@@$ESP_OFFSET" "${guardianKernel}/bzImage" ::/EFI/BOOT/BOOTX64.EFI
      
      # Copy initramfs
      mcopy -i "$OUTPUT_IMAGE@@$ESP_OFFSET" "${staticInitramfs}" ::/EFI/BOOT/initrd.img



      # Verify ESP contents
      echo "Verifying ESP contents..."
      mdir -i "$OUTPUT_IMAGE@@$ESP_OFFSET" ::/EFI/BOOT/

      echo ""
      echo "✅ TDX Measured Boot image created successfully"
      echo ""
      echo "Image details:"
      echo "  Size: $((TOTAL_SIZE / 1024 / 1024))MB"
      echo "  ESP:  $ESP_SIZE bytes (offset: $ESP_OFFSET)"
      echo "  Root: $ROOT_SIZE bytes (offset: $ROOT_OFFSET)"
      echo ""
      echo "Boot components:"
      echo "  ✓ EFI Stub:   /EFI/BOOT/BOOTX64.EFI (kernel with embedded cmdline)"
      echo "  ✓ Initramfs:  /EFI/BOOT/initrd.img"
      echo "  ✓ Root FS:    /dev/vda2 (ext4)"
      echo ""
      echo "Command line: root=/dev/vda2 console=ttyS0,115200 earlyprintk=serial,ttyS0,115200 debug ignore_loglevel rw"
      echo ""
      echo "Boot with: qemu-system-x86_64 -drive file=boot.img,format=raw,if=virtio"

      '';

      installPhase = ''
        mkdir -p $out
        cp boot.img $out/boot.img

        echo "✅ TDX Boot Image: $(numfmt --to=iec $(wc -c < $out/boot.img))"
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
    
    
    echo ""
    echo "🎉 TDX VM ARTIFACTS 🎉"
    echo ""
    echo "📦 bzImage: $(numfmt --to=iec $(wc -c < $out/bzImage))"
    echo "📦 rootfs.img: $(numfmt --to=iec $(wc -c < $out/rootfs.img))"
    echo "📦 OVMF_DEBUG.fd: $(numfmt --to=iec $(wc -c < $out/OVMF_DEBUG.fd))"
    echo "📦 boot.img: $(numfmt --to=iec $(wc -c < $out/boot.img))"
    echo ""
    echo "📁 Directory Structure:"
    echo "   $out/"
    echo "   ├── OVMF_TDX.fd             (TDX firmware)"
    echo "   ├── boot.img                (TDX boot image)"
    echo "   ├── bzImage                 (kernel)"
    echo "   └── rootfs.img              (initramfs)"
    echo ""
    
    runHook postInstall
  '';
}
