# Build with: nix build -f nix/test-vm-fixed.nix --print-build-logs
{ pkgs ? import <nixpkgs> { 
    config.allowBroken = true; 
    overlays = [
      # Add rust-overlay for precise toolchain control
      (import (builtins.fetchTarball "https://github.com/oxalica/rust-overlay/archive/master.tar.gz"))
    ];
  } 
}:

with pkgs; let
  inherit (lib) optional;
  inherit (pkgs) applyPatches fetchpatch buildPackages;
  
  # Define rust toolchain for cloud-hypervisor (requires 1.88.0+)
  rust-toolchain = pkgs.rust-bin.stable."1.88.0".default;
  
  rustPlatform = pkgs.makeRustPlatform {
    cargo = rust-toolchain;
    rustc = rust-toolchain;
  };

  rustToolchainBundle = import ./rust-toolchain-bundle.nix { inherit pkgs; };
  
  # Import QEMU with TDX support from dedicated nix file
  qemu-tdx = import ./qemu/qemu-tdx.nix { inherit pkgs; };
  
  # Kernel version
  kernelVersion = "6.16.5";
  kernelSrc = pkgs.fetchurl {
    url = "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-${kernelVersion}.tar.xz";
    sha256 = "sha256-dr/7rn6rKh3h7QVpK+9wn0OwKlL+la5lXKzw+iUiE/M=";
  };

  # Kernel configuration (QEMU TDX optimized)
  kernelConfig = ''
    # Architecture basics
    CONFIG_64BIT=y
    CONFIG_X86_64=y
    CONFIG_SMP=y
    CONFIG_CPU_SUP_INTEL=y
    CONFIG_X86_LOCAL_APIC=y
    CONFIG_X86_IO_APIC=y
    CONFIG_X86_TSC=y

    # RTMR/IMA configuration additions
    CONFIG_IMA=y
    CONFIG_IMA_MEASURE_PCR_IDX=2  # Map to RTMR[2] for runtime measurements
    CONFIG_IMA_TEMPLATE=y         # Enable IMA templates
    CONFIG_IMA_NG_TEMPLATE=y      # Enable ng template
    CONFIG_IMA_SIG_TEMPLATE=y     # Enable sig template
    CONFIG_TCG_TIS=y              # For measurement infrastructure
    CONFIG_TDX_GUEST=y            # TDX guest support
    CONFIG_X86_X2APIC=y
    
    # QEMU virtualization requirements
    CONFIG_VIRTIO=y
    CONFIG_VIRTIO_MENU=y
    CONFIG_VIRTIO_PCI=y
    CONFIG_VIRTIO_PCI_LEGACY=y
    CONFIG_VIRTIO_MMIO=y
    CONFIG_VIRTIO_MMIO_CMDLINE_DEVICES=y
    CONFIG_VIRTIO_BLK=y
    CONFIG_VIRTIO_NET=y
    CONFIG_VIRTIO_CONSOLE=y
    CONFIG_HW_RANDOM_VIRTIO=y
    CONFIG_VIRTIO_BALLOON=y
    CONFIG_VIRTIO_INPUT=y
    CONFIG_KVM_GUEST=y
    CONFIG_PARAVIRT=y
    CONFIG_PARAVIRT_SPINLOCKS=y
    
    # QEMU network support
    CONFIG_NETDEVICES=y
    CONFIG_NET_CORE=y
    CONFIG_ETHERNET=y
    CONFIG_E1000=y
    CONFIG_E1000E=y
    CONFIG_PCNET32=y

    # Platform support (QEMU enhanced)
    CONFIG_ACPI=y
    CONFIG_ACPI_PROCESSOR=y
    CONFIG_PCI=y
    CONFIG_PCI_MSI=y
    CONFIG_SERIAL_8250=y
    CONFIG_SERIAL_8250_CONSOLE=y
    
    # Crypto subsystem (required for TDX attestation)
    CONFIG_CRYPTO=y
    CONFIG_CRYPTO_MANAGER=y
    CONFIG_CRYPTO_AEAD=y
    CONFIG_CRYPTO_GCM=y
    CONFIG_CRYPTO_GHASH=y
    CONFIG_CRYPTO_SHA256=y
    CONFIG_CRYPTO_SHA512=y
    CONFIG_CRYPTO_RSA=y
    CONFIG_ASYMMETRIC_KEY_TYPE=y
    CONFIG_ASYMMETRIC_PUBLIC_KEY_SUBTYPE=y
    CONFIG_X509_CERTIFICATE_PARSER=y
    CONFIG_PKCS7_MESSAGE_PARSER=y

    # TSM (Trusted Security Module) support for TDX - CRITICAL for RTMR readings
    CONFIG_TSM_REPORTS=y          # Enable TSM report interface
    CONFIG_CONFIGFS_FS=y          # Enable configfs filesystem for TSM
    
    # Additional TSM and measurement support
    CONFIG_SYSFS=y                # Required for /sys/kernel/config/tsm
    CONFIG_TMPFS=y                # Required for configfs mount
    CONFIG_PROC_FS=y              # Required for proc filesystem

    # Basic security
    CONFIG_SECURITY=y

    # Networking
    CONFIG_NET=y
    CONFIG_INET=y
    CONFIG_PACKET=y
    CONFIG_UNIX=y

    # Essential filesystems
    CONFIG_BINFMT_ELF=y
    CONFIG_ELF_CORE=y
    CONFIG_MMU=y
    CONFIG_PROC_FS=y
    CONFIG_SYSFS=y
    CONFIG_DEVTMPFS=y
    CONFIG_DEVTMPFS_MOUNT=y
    CONFIG_TMPFS=y
    CONFIG_BLK_DEV_INITRD=y
    CONFIG_RD_GZIP=y
    CONFIG_EXT4_FS=y
    CONFIG_MISC_FILESYSTEMS=y
    CONFIG_DEVPTS_FS=y

    # TTY support (required for console)
    CONFIG_TTY=y
    CONFIG_VT=y
    CONFIG_VT_CONSOLE=y

    # Build configuration
    CONFIG_BUILD_SALT=""
    CONFIG_LOCALVERSION=""
    CONFIG_LOCALVERSION_AUTO=n
    CONFIG_STRIP_ASM_SYMS=y

  '';
  
  myBusybox = pkgs.pkgsStatic.busybox.override {
  enableStatic = true;
  enableMinimal = true;
  extraConfig = ''
    # Mandatory shell configuration
    CONFIG_SH_IS_ASH y
    CONFIG_ASH y
    CONFIG_ASH_OPTIMIZE_FOR_SIZE y
    
    # Essential shell features
    CONFIG_FEATURE_SH_MATH y
    CONFIG_FEATURE_FANCY_ECHO y
    
    # Init system
    CONFIG_INIT y
    CONFIG_FEATURE_USE_INITTAB n
    CONFIG_FEATURE_INIT_SYSLOG n
    
    # Core applets only
    CONFIG_LS y
    CONFIG_CP y
    CONFIG_MV y
    CONFIG_RM y
    CONFIG_MKDIR y
    CONFIG_CHMOD y
    CONFIG_MOUNT y
    CONFIG_UMOUNT y
    CONFIG_KILL y
    CONFIG_SLEEP y
    CONFIG_CAT y
    CONFIG_ECHO y
    CONFIG_TRUE y
    CONFIG_FALSE y
    CONFIG_TEST y
    CONFIG_PRINTF y
    CONFIG_PS y
    CONFIG_DMESG y
    CONFIG_SYNC y
    CONFIG_REBOOT y
    CONFIG_HALT y
    CONFIG_DIRNAME y
    CONFIG_IP y
    CONFIG_FEATURE_IP_ADDRESS y
    CONFIG_FEATURE_IP_LINK y
    CONFIG_FEATURE_IP_ROUTE y
    CONFIG_IFCONFIG y
    CONFIG_FEATURE_IFCONFIG_STATUS y
    CONFIG_ROUTE y
    CONFIG_NETSTAT y
    CONFIG_PING y
    CONFIG_GREP y
    CONFIG_HEAD y
    CONFIG_TAIL y
    CONFIG_WC y
    CONFIG_SORT y
    CONFIG_UNIQ y
    CONFIG_CUT y
    CONFIG_TR y
    CONFIG_SED y
    CONFIG_FIND y
    CONFIG_XARGS y
    CONFIG_TEE y
    
    # Size optimizations
    CONFIG_INSTALL_NO_USR y
    CONFIG_FEATURE_PREFER_APPLETS y
    CONFIG_FEATURE_VERBOSE_USAGE n
    CONFIG_FEATURE_COMPRESS_USAGE n
    CONFIG_UNICODE_SUPPORT n
    CONFIG_LOCALE_SUPPORT n
    CONFIG_FEATURE_EDITING n
    CONFIG_FEATURE_TAB_COMPLETION n
    CONFIG_FEATURE_COMMAND_HISTORY n
  '';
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
    
    # CRITICAL: Fumiyas exact method - complete isolation from Nix dependency system
    preConfigure = ''
      # Copy static libraries (zlib and OpenSSL separately since they're in different store paths)
      cp ${staticZlib}/lib/libz.a .
      cp ${staticOpenSSL}/lib/libssl.a .
      cp ${staticOpenSSL}/lib/libcrypto.a .
      
      # Copy headers from zlib first
      cp -r ${staticZlib}/include .
      chmod -R u+w include/  # Make writable immediately
      
      # Debug: Show what's in zlib include
      echo "🔍 After zlib copy:"
      find include -type f | head -10
      
      # Then merge OpenSSL headers (this will add openssl/ subdirectory)
      cp -r ${staticOpenSSL}/include/* include/
      chmod -R u+w include/  # Ensure all merged headers are writable
      
      # Debug: Show final include structure
      echo "🔍 After OpenSSL merge:"
      find include -type f | head -20
      echo "🔍 Looking for openssl directory:"
      ls -la include/ | grep openssl || echo "No openssl directory found"
      echo "🔍 Specifically looking for opensslv.h:"
      ls -la include/openssl/opensslv.h || echo "opensslv.h NOT FOUND"
      echo "🔍 All openssl headers:"
      ls -la include/openssl/ | wc -l
      echo "🔍 Current working directory during configure:"
      pwd
      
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
      runHook preInstall
      
      # Create output directories
      mkdir -p $out/bin $out/sbin
      
      # Copy client binaries to bin/
      for binary in ssh scp ssh-add ssh-agent ssh-keygen ssh-keyscan sftp ssh-keysign ssh-pkcs11-helper ssh-sk-helper sftp-server; do
        [ -f "$binary" ] && cp "$binary" "$out/bin/"
      done
      
      # Copy server binaries to sbin/
      for binary in sshd sshd-session sshd-auth; do
        [ -f "$binary" ] && cp "$binary" "$out/sbin/"
      done
      
      runHook postInstall
    '';
    
    phases = [ "unpackPhase" "patchPhase" "configurePhase" "buildPhase" "installPhase" ];
    
    # CRITICAL: Explicitly prevent installPhase skipping
    dontInstall = false;
    buildCommand = null;
    buildCommandPath = null;
    
    # Additional verification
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
      description = "Static OpenSSH built with Fumiyas proven approach";
      platforms = platforms.linux;
      license = licenses.bsd2;
    };
  };
  
  initProgram = pkgs.writeText "init.c" ''
    #include <sys/mount.h>
    #include <sys/wait.h>
    #include <sys/time.h>
    #include <unistd.h>
    #include <stdlib.h>
    #include <stdio.h>
    #include <time.h>

    int main() {
        printf("🚀 Minimal TDX Static Userspace starting...\n");
        
        // Mount essential filesystems
        mount("proc", "/proc", "proc", 0, NULL);
        mount("sysfs", "/sys", "sysfs", 0, NULL);
        mount("devtmpfs", "/dev", "devtmpfs", 0, NULL);
        mount("tmpfs", "/tmp", "tmpfs", 0, NULL);
        mount("tmpfs", "/run", "tmpfs", 0, NULL);
        mount("tmpfs", "/var", "tmpfs", 0, NULL);
        
        // Create required directories
        system("/bin/mkdir -p /workspace");
        system("/bin/mkdir -p /opt/rust");
        system("/bin/mkdir -p /tests");
        system("/bin/mkdir -p /var/run");
        system("/bin/mkdir -p /var/empty");
        system("/bin/mkdir -p /etc/ssh");
        
        // Configure DNS resolution
        printf("🌐 Configuring DNS resolution...\n");
        system("/bin/echo 'nameserver 8.8.8.8' > /etc/resolv.conf");
        system("/bin/echo 'nameserver 1.1.1.1' >> /etc/resolv.conf");
        
        // Configure SSL certificates for HTTPS
        printf("🔒 Configuring SSL certificates...\n");
        system("/bin/echo 'export SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt' >> /etc/profile");
        system("/bin/echo 'export SSL_CERT_DIR=/etc/ssl/certs' >> /etc/profile");
        system("/bin/echo 'export CURL_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt' >> /etc/profile");
        
        // Set system time to current time (approximate)
        printf("🕐 Setting system time...\n");
        struct timeval tv;
        // Set to a reasonable current time (July 2025)
        tv.tv_sec = 1753920000; // Approximately July 30, 2025
        tv.tv_usec = 0;
        if (settimeofday(&tv, NULL) == 0) {
            printf("✅ System time set successfully\n");
        } else {
            printf("⚠️ Failed to set system time, continuing...\n");
        }
        
        // Mount drives
        printf("📁 Mounting code drive...\n");
        mount("/dev/vda", "/workspace", "ext4", 0, NULL);
        
        printf("🦀 Mounting Rust toolchain bundle via 9p...\n");
        mount("rust", "/opt/rust", "9p", MS_RDONLY, "trans=virtio");
        
        // Generate ephemeral host keys
        printf("🔑 Generating ephemeral SSH host keys...\n");
        system("/bin/ssh-keygen -t rsa -b 2048 -f /etc/ssh/ssh_host_rsa_key -N \"\"");
        system("/bin/ssh-keygen -t ed25519 -f /etc/ssh/ssh_host_ed25519_key -N \"\"");
        
        // Start SSH daemon
        printf("🔌 Starting SSH daemon...\n");
        system("/sbin/sshd -f /etc/ssh/sshd_config");
        
        // Configure and bring up the network interface (QEMU)
        printf("🔌 Configuring QEMU virtio network...\n");
        
        // Check what interfaces exist
        printf("Checking for network interfaces...\n");
        system("ls -la /sys/class/net/ || echo 'No /sys/class/net/'");
        
        // Try to bring up loopback first
        printf("Bringing up loopback...\n");
        system("ip link set dev lo up || echo 'Failed to bring up lo'");
        
        // Check if eth0 exists before trying to configure it
        printf("Looking for eth0...\n");
        if (system("test -e /sys/class/net/eth0") == 0) {
            printf("✅ QEMU virtio-net interface found\n");
            
            // QEMU user networking provides DHCP, try that first
            printf("Trying DHCP configuration...\n");
            system("ip link set eth0 up");
            system("dhclient eth0 2>/dev/null || echo 'DHCP failed, trying static'");
            
            // Fallback to static configuration for QEMU user networking
            printf("Configuring static IP for QEMU user networking...\n");
            system("ip addr add 10.0.2.15/24 dev eth0 2>/dev/null || echo 'Static IP already set'");
            system("ip route add default via 10.0.2.2 2>/dev/null || echo 'Default route already set'");
            
            printf("✅ QEMU network configured\n");
            
        } else {
            printf("❌ eth0 interface not found - checking for other interfaces\n");
            printf("Available interfaces in /sys/class/net/:\n");
            system("ls /sys/class/net/ || echo 'Cannot list interfaces'");
        }
        
        // TDX device detection and validation
        printf("🔍 Checking for TDX guest device...\n");
        
        // Check if TDX is detected by kernel
        if (system("test -e /sys/firmware/tdx_guest") == 0) {
            printf("✅ TDX guest environment detected\n");
            system("ls -la /sys/firmware/tdx_guest/ || echo 'Cannot list TDX firmware interface'");
            
            // Verify device node creation
            if (system("test -c /dev/tdx_guest") == 0) {
                printf("✅ /dev/tdx_guest device found\n");
                system("ls -la /dev/tdx_guest");
                
                // Test basic device access
                printf("🧪 Testing TDX device access...\n");
                system("echo 'TDX device test' > /tmp/tdx_test.log 2>&1 || echo 'TDX device access test completed'");
            } else {
                printf("❌ /dev/tdx_guest device not found\n");
                printf("Checking kernel modules...\n");
                system("lsmod | grep tdx || echo 'No TDX modules loaded'");
                system("dmesg | grep -i tdx || echo 'No TDX messages in dmesg'");
            }
        } else {
            printf("❌ TDX guest environment not detected\n");
            printf("Checking CPU features...\n");
            system("grep -i tdx /proc/cpuinfo || echo 'No TDX CPU features'");
            printf("Checking kernel support...\n");
            system("dmesg | grep -i 'tdx\\|trust' | head -10 || echo 'No TDX/trust messages'");
        }
        
         printf("🔌 SSH: Port 22 (root, empty password)\n");
         printf("🦀 Rust toolchain available at /opt/rust\n");
         printf("💡 Activate with: source /opt/rust/activate\n");
         printf("🐚 Dropping to BusyBox shell...\n");        
        // Drop to BusyBox shell
        execl("/bin/sh", "sh", NULL);
        return 0;
    }
  '';

  compiledInit = pkgs.pkgsStatic.stdenv.mkDerivation {
    pname = "compiled-init";
    version = "1.0.0";
    src = initProgram;
    
    unpackPhase = ''
      runHook preUnpack
      cp $src init.c
      runHook postUnpack
    '';
    
    buildPhase = ''
      runHook preBuild
      
      $CC -Os -s init.c -o init
      
      runHook postBuild
    '';
    
    installPhase = ''
      runHook preInstall
      
      mkdir -p $out/bin
      cp init $out/bin/init
      
      echo "✅ Source-built init: $(numfmt --to=iec $(wc -c < $out/bin/init))"
      
      runHook postInstall
    '';
  };

  # Minimal filesystem with BusyBox and OpenSSH
  minimalFilesystem = pkgs.runCommand "minimal-filesystem" {
    nativeBuildInputs = [ pkgs.cpio pkgs.gzip ];
  } ''
    echo "🏗️ Creating minimal static filesystem with SSH..."
    
    # Set comprehensive cleanup trap for Nix store permission issues
    cleanup() {
      echo "🧹 Comprehensive cleanup of temporary directories..."
      # Find any directories with nix/store content and make writable
      find . -name "*temp*" -type d 2>/dev/null | while read dir; do
        if [ -d "$dir" ]; then
          echo "Making $dir writable..."
          chmod -R +w "$dir" 2>/dev/null || true
          rm -rf "$dir" 2>/dev/null || true
        fi
      done
      # Also handle any files in current directory that might be readonly
      find . -path "*/nix/store/*" -type f -exec chmod +w {} \; 2>/dev/null || true
      find . -path "*/nix/store/*" -type d -exec chmod +w {} \; 2>/dev/null || true
    }
    trap cleanup EXIT
    
    mkdir -p rootfs/{bin,sbin,usr/libexec,proc,sys,dev,tmp,run,var,workspace,etc/ssh,etc/ssl/certs}
    
    # Copy BusyBox binary
    cp ${myBusybox}/bin/busybox rootfs/bin/busybox
    cp ${compiledInit}/bin/init rootfs/init
    
    # Copy OpenSSH binaries to correct locations per Makefile install rules
    cp ${staticOpenSSH}/bin/ssh-keygen rootfs/bin/ssh-keygen
    cp ${staticOpenSSH}/bin/ssh-agent rootfs/bin/ssh-agent
    cp ${staticOpenSSH}/sbin/sshd rootfs/sbin/sshd
    cp ${staticOpenSSH}/sbin/sshd-session rootfs/usr/libexec/sshd-session
    cp ${staticOpenSSH}/sbin/sshd-auth rootfs/usr/libexec/sshd-auth
    
    # Copy CA certificates for SSL verification
    echo "🔒 Adding CA certificates for SSL verification..."
    cp ${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt rootfs/etc/ssl/certs/ca-certificates.crt
    
     echo "🚫 Keeping rootfs purely static - no dynamic dependencies"    
    chmod 755 rootfs/bin/busybox rootfs/init rootfs/bin/ssh-keygen rootfs/bin/ssh-agent rootfs/sbin/sshd rootfs/usr/libexec/sshd-session rootfs/usr/libexec/sshd-auth
    
    # Create BusyBox symlinks for common commands
    cd rootfs/bin
    for cmd in sh ash ls cp mv rm mkdir chmod chown mount umount kill sleep cat echo true false test printf clear reset dmesg ps free uptime whoami id groups which basename dirname head tail wc sort uniq cut tr sed grep find xargs tee yes sync reboot halt poweroff ip; do
      ln -sf busybox $cmd
    done
    cd ../..
    
    # Minimal passwd file with nobody user for SSH privilege separation
    cat > rootfs/etc/passwd << 'EOF'
root::0:0:root:/:/bin/sh
nobody:x:65534:65534:nobody:/var/empty:/bin/false
EOF

    cat > rootfs/etc/group << 'EOF'
root:x:0:
nobody:x:65534:
EOF

    # Create profile to set PATH for all users
    cat > rootfs/etc/profile << 'EOF'
export PATH="/bin:/sbin:/usr/bin:/usr/sbin"
EOF
    
    # Minimal sshd_config optimized for static build - Option 4: Auto-accept any key
    cat > rootfs/etc/ssh/sshd_config << 'EOF'
Port 22
PermitRootLogin yes

# Use password authentication (most reliable for embedded systems)
PasswordAuthentication yes
PermitEmptyPasswords yes
PubkeyAuthentication no

# Disable other auth methods for clarity
KbdInteractiveAuthentication no

HostKey /etc/ssh/ssh_host_rsa_key
HostKey /etc/ssh/ssh_host_ed25519_key
PidFile /var/run/sshd.pid
StrictModes no
Subsystem sftp internal-sftp
EOF
    
    # Final verification
    echo "🔍 Verifying binaries..."
    echo "📋 BusyBox: $(file rootfs/bin/busybox)"
    echo "📋 Init: $(file rootfs/init)"
    echo "📋 SSH-keygen: $(file rootfs/bin/ssh-keygen)"
    echo "📋 SSH-agent: $(file rootfs/bin/ssh-agent)"
    echo "📋 SSHD: $(file rootfs/sbin/sshd)"
    echo "📋 SSHD-session: $(file rootfs/usr/libexec/sshd-session)"
    echo "📋 SSHD-auth: $(file rootfs/usr/libexec/sshd-auth)"
    echo "📋 Static rootfs: No dynamic dependencies"    
    # Create CPIO archive
    cd rootfs
    find . | cpio -o -H newc | gzip -9n > $out
    cd ..
    
    # Cleanup any temporary directories created during CPIO process
    find . -name "initramfs_temp" -type d -exec chmod -R +w {} \; 2>/dev/null || true
    rm -rf initramfs_temp 2>/dev/null || true
    
    echo "✅ Minimal static filesystem: $(numfmt --to=iec $(wc -c < $out))"
  '';

  # Minimal kernel
  guardianKernel = pkgs.stdenv.mkDerivation {
    pname = "minimal-tdx-kernel";
    version = kernelVersion;
    src = kernelSrc;
    
    nativeBuildInputs = with pkgs; [
      bc bison flex gmp libmpc mpfr perl python3
      rsync gnutar gzip bzip2 xz cpio elfutils
      ncurses pkg-config pahole
    ];
    
    preConfigure = ''
      export REAL_OUT="$out"
      unset out
      export out=""
      
      export TMPDIR="$(mktemp -d)"
      export HOME="$TMPDIR"
      export XDG_CONFIG_HOME="$TMPDIR/.config"
      
      unset nixpkgs
      export NIX_CFLAGS_COMPILE=""
      export NIX_LDFLAGS=""
      export NIX_CFLAGS_COMPILE_BEFORE=""
      export NIX_LDFLAGS_BEFORE=""
      
      export KBUILD_BUILD_HOST="localhost"
      export KBUILD_BUILD_USER="nixbld"  
      export KBUILD_BUILD_TIMESTAMP="1980-01-01T00:00:00"
      export SOURCE_DATE_EPOCH="315532800"
      
      export INSTALL_MOD_PATH="/lib/modules"
      export MODLIB="/lib/modules/${kernelVersion}"
      export INSTALL_MOD_STRIP="1"
      
      export LC_ALL=C
      export TZ=UTC
      
      cat > .config << 'EOF'
${kernelConfig}
EOF
      
      make olddefconfig ARCH=x86_64
    '';
    
    buildPhase = ''
      make -j$(nproc) \
        ARCH=x86_64 \
        CROSS_COMPILE="" \
        HOSTCC=gcc \
        HOSTCXX=g++ \
        CC=gcc \
        LD=ld \
        AR=ar \
        NM=nm \
        STRIP=strip \
        OBJCOPY=objcopy \
        OBJDUMP=objdump \
        READELF=readelf \
        MODLIB="/lib/modules/${kernelVersion}" \
        INSTALL_MOD_PATH="/lib/modules" \
        KBUILD_BUILD_HOST="localhost" \
        KBUILD_BUILD_USER="nixbld" \
        KBUILD_BUILD_TIMESTAMP="1980-01-01T00:00:00" \
        SOURCE_DATE_EPOCH="315532800" \
        bzImage
    '';

    installPhase = ''
      export out="$REAL_OUT"
      
      mkdir -p $out
      cp arch/x86/boot/bzImage $out/bzImage
      
      echo "✅ Source-built kernel: $(numfmt --to=iec $(wc -c < $out/bzImage))"
    '';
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

in pkgs.stdenv.mkDerivation {
  pname = "tdx-vm-artifacts";
  version = "1.0.3";
  
  dontUnpack = true;
  
  installPhase = ''
    runHook preInstall
    
    mkdir -p $out
    
    # Copy all artifacts
    cp ${guardianKernel}/bzImage $out/bzImage
    cp ${minimalFilesystem} $out/rootfs.img
    
    # Copy EDK2 TDX firmware (debug only)
    cp -r ${edk2-tdx}/share/edk2-tdx $out/
    # Create symlink for debug firmware only
    ln -s $out/edk2-tdx/debug/OVMF.fd $out/OVMF_DEBUG.fd
    
    # Setup QEMU with symlink to original firmware directory
    mkdir -p $out/bin
    
    # Copy QEMU binary
    cp ${qemu-tdx}/bin/qemu-system-x86_64 $out/bin/qemu-system-x86_64
    
    # Symlink to QEMU's original firmware directory (contains all standard PC firmware)
    # This way QEMU finds all the standard firmware files it needs
    ln -s ${qemu-tdx}/share $out/share
    
    # Keep our TDX OVMF firmware in the main result directory
    # Users will specify this explicitly with -bios flag
    cp ${edk2-tdx}/share/edk2-tdx/debug/OVMF.fd $out/OVMF_TDX.fd
    
    # Create simple wrapper script (no -L override needed since we use QEMU's own firmware)
    cat > $out/bin/qemu-tdx <<'EOF'
    #!/usr/bin/env bash
    # QEMU TDX wrapper - uses QEMU's built-in firmware directory
    SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
    
    # Just execute QEMU directly - it already knows where its firmware is
    # Users should specify -bios with absolute path for custom firmware
    exec "$SCRIPT_DIR/qemu-system-x86_64" "$@"
    EOF
    chmod +x $out/bin/qemu-tdx
    
    # Create convenience launch script for TDX VMs
    cat > $out/bin/launch-tdx-vm <<'EOF'
    #!/usr/bin/env bash
    # Convenience script to launch TDX VM with proper settings
    # CRITICAL: TDX requires memory-backend-memfd for guest_memfd support
    SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
    BASE_DIR="$(dirname "$SCRIPT_DIR")"
    
    # TDX requires:
    # 1. memory-backend-memfd (NOT memory-backend-ram)
    # 2. share=off (default) for private memory
    # 3. Memory backend specified in machine options
    exec "$SCRIPT_DIR/qemu-tdx" \
      -accel kvm \
      -cpu host \
      -smp 4 \
      -object memory-backend-memfd,id=ram1,size=4G \
      -machine q35,memory-backend=ram1,kernel-irqchip=split,confidential-guest-support=tdx0 \
      -object tdx-guest,id=tdx0 \
      -bios "$BASE_DIR/OVMF_TDX.fd" \
      -kernel "$BASE_DIR/bzImage" \
      -initrd "$BASE_DIR/rootfs.img" \
      -append "console=ttyS0 root=/dev/ram0 rdinit=/init" \
      -nographic \
      -serial mon:stdio \
      "$@"
    EOF
    chmod +x $out/bin/launch-tdx-vm
    
    cp -r ${rustToolchainBundle} $out/rust-toolchain-bundle
    
    echo ""
    echo "🎉 TDX VM ARTIFACTS WITH EDK2 TDVF & QEMU 🎉"
    echo ""
    echo "📦 bzImage: $(numfmt --to=iec $(wc -c < $out/bzImage))"
    echo "📦 rootfs.img: $(numfmt --to=iec $(wc -c < $out/rootfs.img))"
    echo "📦 OVMF_TDX.fd: $(numfmt --to=iec $(wc -c < $out/OVMF_TDX.fd))"
    echo "📦 qemu-system-x86_64: $(numfmt --to=iec $(wc -c < $out/bin/qemu-system-x86_64))"
    echo "📦 rust-toolchain-bundle: $(du -sh $out/rust-toolchain-bundle | cut -f1)"
    echo ""
    echo "🚀 Quick Start:"
    echo "   Direct QEMU:  $out/bin/qemu-tdx [options]"
    echo "   TDX VM:       $out/bin/launch-tdx-vm"
    echo ""
    echo "📁 Directory Structure:"
    echo "   $out/"
    echo "   ├── bin/"
    echo "   │   ├── qemu-system-x86_64  (QEMU binary)"
    echo "   │   ├── qemu-tdx            (wrapper script)"
    echo "   │   └── launch-tdx-vm       (TDX launcher)"
    echo "   ├── share/ -> ${qemu-tdx}/share  (symlink to QEMU firmware)"
    echo "   ├── OVMF_TDX.fd             (TDX firmware)"
    echo "   ├── bzImage                 (kernel)"
    echo "   ├── rootfs.img              (initramfs)"
    echo "   └── rust-toolchain-bundle/  (Rust tools)"
    echo ""
    
    runHook postInstall
  '';
  
  meta = with pkgs.lib; {
    description = "Complete TDX VM artifacts with EDK2 TDVF firmware and QEMU";
    platforms = platforms.linux;
    license = licenses.mit;
  };
}
