{
  stdenv, lib, fetchurl, bc, bison, flex, gmp, libmpc, mpfr, perl, python3
, rsync, gnutar, gzip, bzip2, xz, cpio, elfutils, ncurses, pkg-config, pahole
, kmod, openssl, buildPackages
}:

let
  version = "6.16.5";
  
  src = fetchurl {
    url = "mirror://kernel/linux/kernel/v6.x/linux-${version}.tar.xz";
    sha256 = "sha256-dr/7rn6rKh3h7QVpK+9wn0OwKlL+la5lXKzw+iUiE/M=";
  };

in stdenv.mkDerivation rec {
  pname = "linux-tdx-minimal";
  inherit version src;

  nativeBuildInputs = [
    bc bison flex gmp libmpc mpfr perl python3
    rsync gnutar gzip bzip2 xz cpio elfutils
    ncurses pkg-config pahole kmod openssl
  ] ++ lib.optional (stdenv.hostPlatform != stdenv.buildPlatform) buildPackages.stdenv.cc;

  # Prevent nixpkgs stdenv from interfering with kernel build
  hardeningDisable = [ "format" "pic" "stackprotector" "fortify" ];
  
  # Kernel build environment
  makeFlags = [
    "ARCH=x86_64"
    "CROSS_COMPILE=${stdenv.cc.targetPrefix}"
  ];

  prePatch = ''
    # Ensure we have a clean source
    patchShebangs scripts/
  '';

  configurePhase = ''
    runHook preConfigure
    
    echo "🔧 Starting with Linux kernel's official tinyconfig..."
    
    # Start with kernel's official minimal configuration
    # This is maintained by kernel developers as the absolute minimum
    make $makeFlags tinyconfig
    
    echo "✅ Tinyconfig baseline applied"
    echo "🔧 Adding essential TDX hypervisor features..."
    
    # === TDX HOST CORE REQUIREMENTS ===
    # Based on kernel source analysis in arch/x86/Kconfig
    scripts/config --enable INTEL_TDX_HOST      # Primary TDX host support
    scripts/config --enable KVM                 # Kernel-based Virtual Machine
    scripts/config --enable KVM_INTEL           # Intel VT-x support
    scripts/config --enable VIRTUALIZATION      # Virtualization infrastructure
    
    # === MANDATORY TDX DEPENDENCIES ===
    # From arch/x86/Kconfig dependencies analysis
    scripts/config --enable CPU_SUP_INTEL       # Intel CPU support (required)
    scripts/config --enable X86_X2APIC          # Extended APIC (required by TDX)
    scripts/config --enable X86_MCE             # Machine Check Exception (required)
    scripts/config --enable CONTIG_ALLOC        # Contiguous memory allocation (required)
    
    # === TDX MEMORY ENCRYPTION ===
    scripts/config --enable INTEL_TME           # Total Memory Encryption
    scripts/config --enable X86_VMX             # VMX instructions
    
    # === PLATFORM ESSENTIALS FOR SERVER ===
    scripts/config --enable ACPI                # ACPI support (required for server hardware)
    scripts/config --enable PCI                 # PCI bus support (required)
    scripts/config --enable HOTPLUG_PCI         # PCIe hot-plug support
    scripts/config --enable SMP                 # Multi-processor support
    
    # === MINIMAL NETWORKING (QEMU user networking) ===
    scripts/config --enable NET                 # Network support
    scripts/config --enable INET                # TCP/IP networking
    scripts/config --enable PACKET              # Packet sockets (for QEMU)
    scripts/config --enable UNIX                # Unix domain sockets
    scripts/config --enable TUN                 # TUN/TAP support (for QEMU networking)
    
    # === ESSENTIAL FILESYSTEMS ===
    scripts/config --enable PROC_FS             # /proc filesystem
    scripts/config --enable SYSFS               # /sys filesystem  
    scripts/config --enable DEVTMPFS            # Device filesystem
    scripts/config --enable DEVTMPFS_MOUNT      # Auto-mount devtmpfs
    scripts/config --enable TMPFS               # Temporary filesystem
    scripts/config --enable EXT4_FS             # EXT4 for root filesystem
    
    # === CONSOLE/TTY (Essential for headless server) ===
    scripts/config --enable TTY                 # TTY support
    scripts/config --enable SERIAL_8250         # 8250/16550 serial support
    scripts/config --enable SERIAL_8250_CONSOLE # Console on 8250/16550 serial port
    
    # === ESSENTIAL BINARY SUPPORT ===
    scripts/config --enable BINFMT_ELF          # ELF binary format support
    scripts/config --enable MMU                 # Memory management unit
    
    # === MINIMAL SECURITY FRAMEWORK ===
    scripts/config --enable SECURITY            # Security framework (required for keys)
    scripts/config --enable KEYS                # Key retention service
    
    # === EXCLUDE CONFLICTING FEATURES ===
    # TDX and KEXEC are mutually exclusive per kernel documentation
    scripts/config --disable KEXEC              # Disable kexec (conflicts with TDX)
    scripts/config --disable KEXEC_CORE         # Disable kexec core (conflicts with TDX)
    scripts/config --disable KEXEC_FILE         # Disable kexec file loading
    
    # === PERFORMANCE: DISABLE DEBUGGING ===
    scripts/config --disable DEBUG_KERNEL       # No kernel debugging
    scripts/config --disable DEBUG_INFO         # No debug information
    scripts/config --disable MAGIC_SYSRQ        # No magic SysRq key
    
    # === SIZE OPTIMIZATION ===  
    scripts/config --disable MODULES            # No loadable modules (static kernel)
    scripts/config --disable MODULE_UNLOAD      # No module unloading
    scripts/config --disable SWAP               # No swap support (hypervisor)
    
    # === EXPLICITLY DISABLE ATTACK SURFACE ===
    scripts/config --disable SOUND              # No audio support
    scripts/config --disable AC97_BUS           # No AC97 bus (prevents sound/ac97_bus.o compilation)
    scripts/config --disable AC97_BUS_NEW       # No new AC97 bus support
    scripts/config --disable REGMAP_AC97        # No AC97 regmap (prevents AC97_BUS auto-enable)
    scripts/config --disable DRM                # No graphics drivers  
    scripts/config --disable FB                 # No framebuffer
    scripts/config --disable USB                # No USB support
    scripts/config --disable WIRELESS           # No wireless support
    scripts/config --disable BT                 # No Bluetooth
    scripts/config --disable PM                 # No power management (always-on server)
    scripts/config --disable HIBERNATION        # No hibernation
    scripts/config --disable SUSPEND            # No suspend
    
    echo "✅ TDX-specific configuration applied"
    
    # Validate configuration
    make $makeFlags olddefconfig
    
    echo "🔍 Final kernel configuration summary:"
    echo "Kernel version: $(make -s kernelversion)"
    echo "Enabled options: $(grep -c "=y" .config)"
    echo "Module options: $(grep -c "=m" .config)"
    echo "Disabled options: $(grep -c "is not set" .config)"
    
    runHook postConfigure
  '';

  buildPhase = ''
    runHook preBuild
    
    echo "🔨 Building ultra-minimal TDX kernel..."
    
    # Build kernel with optimizations for size
    make $makeFlags -j$NIX_BUILD_CORES \
      KCFLAGS="-Os" \
      KCPPFLAGS="-Os" \
      bzImage
    
    echo "✅ Kernel build complete"
    echo "📦 Kernel size: $(ls -lah arch/x86/boot/bzImage | awk '{print $5}')"
    
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    
    mkdir -p $out
    
    # Install kernel image
    cp arch/x86/boot/bzImage $out/bzImage
    
    # Install System.map for debugging (optional)
    cp System.map $out/System.map
    
    # Install .config for reference
    cp .config $out/config
    
    # Create kernel info file
    cat > $out/kernel-info << EOF
# TDX Minimal Kernel Information
Kernel Version: ${version}
Build Date: $(date)
Build Type: Ultra-minimal TDX hypervisor
Base Config: Linux tinyconfig
Architecture: x86_64

# Key Features Enabled:
- Intel TDX Host Support
- KVM/KVM_INTEL Virtualization  
- Minimal Networking (TUN/TAP)
- Serial Console Only
- EXT4 Filesystem
- No Loadable Modules (Static)

# Security Features:
- No Debug Information
- No USB/Wireless/Audio
- No Power Management
- KEXEC Disabled (TDX Requirement)

# Size Optimizations:
- Compiled with -Os
- No Module Support
- Minimal Driver Set

Kernel Image: $out/bzImage
Configuration: $out/config
System Map: $out/System.map
EOF

    echo "📋 Installation complete:"
    echo "  Kernel: $out/bzImage ($(ls -lah $out/bzImage | awk '{print $5}'))"
    echo "  Config: $out/config"  
    echo "  System Map: $out/System.map"
    echo "  Info: $out/kernel-info"
    
    runHook postInstall
  '';

  # Don't strip the kernel
  dontStrip = true;
  dontPatchELF = true;

  meta = with lib; {
    description = "Ultra-minimal Linux kernel optimized for TDX hypervisor role";
    longDescription = ''
      This kernel is built from Linux kernel's official tinyconfig baseline
      with only essential features added for Intel TDX hypervisor functionality.
      
      Features:
      - Based on kernel maintainer's tinyconfig (absolute minimum)
      - Intel TDX host support for confidential computing
      - KVM virtualization with Intel VT-x
      - Minimal networking for QEMU user networking
      - Serial console only (no graphics/audio/USB)
      - Static kernel (no loadable modules)  
      - Size optimized (~1-3MB vs typical ~30MB+)
      
      Target use case: Dedicated TDX hypervisor servers deployed via nixos-anywhere
    '';
    homepage = "https://www.kernel.org/";
    license = licenses.gpl2Only;
    maintainers = [ ];
    platforms = [ "x86_64-linux" ];
    
    # This is a specialized kernel - not for general use
    broken = false;
  };
}
