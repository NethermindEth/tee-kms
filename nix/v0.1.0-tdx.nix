# Approach 2: Full custom derivation with complete control
{ pkgs ? import <nixpkgs> { } }:

pkgs.stdenv.mkDerivation rec {
  pname = "linux-kernel-clean";
  version = "6.15.4";
  
  src = pkgs.fetchurl {
    url = "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-${version}.tar.xz";
    sha256 = "sha256-Dq/WJ7YC9Y1zkX0A5PwxlroYy6Z99plaQqp0dE2O+hY=";
  };
  
  kernelConfig = pkgs.writeText "kernel-config" ''
    CONFIG_INTEL_TDX_GUEST=y
    CONFIG_TDX_GUEST_DRIVER=y
    CONFIG_X86_X2APIC=y
    CONFIG_PARAVIRT=y
    CONFIG_PARAVIRT_SPINLOCKS=y
    CONFIG_VIRTUALIZATION=y
    CONFIG_KVM_GUEST=y
    CONFIG_HYPERVISOR_GUEST=y
    CONFIG_SWIOTLB=y
    CONFIG_ZONE_DMA=y
    CONFIG_BOUNCE=y
    CONFIG_CC_PLATFORM=y
    CONFIG_ARCH_HAS_CC_PLATFORM=y
    CONFIG_FLATMEM=y
    CONFIG_VIRTIO=y
    CONFIG_VIRTIO_PCI=y
    CONFIG_VIRTIO_PCI_MODERN=y
    CONFIG_VIRTIO_MMIO=y
    CONFIG_VIRTIO_NET=y
    CONFIG_VIRTIO_BLK=y
    CONFIG_VIRTIO_CONSOLE=y
    CONFIG_VIRTIO_VSOCK=y
    CONFIG_STRICT_KERNEL_RWX=y
    CONFIG_STRICT_MODULE_RWX=y
    CONFIG_SLAB_FREELIST_RANDOM=y
    CONFIG_SLAB_FREELIST_HARDENED=y
    CONFIG_HARDENED_USERCOPY=y
    CONFIG_FORTIFY_SOURCE=y
    CONFIG_STACKPROTECTOR_STRONG=y
    CONFIG_RETPOLINE=y
    CONFIG_INIT_ON_ALLOC_DEFAULT_ON=y
    CONFIG_INIT_ON_FREE_DEFAULT_ON=y
    # CONFIG_MODULES is not set
    # CONFIG_KPROBES is not set  
    # CONFIG_KEXEC is not set
    # CONFIG_HIBERNATION is not set
    CONFIG_LEGACY_VSYSCALL_NONE=y
    # CONFIG_MODIFY_LDT_SYSCALL is not set
    # CONFIG_USER_NS is not set
    # CONFIG_DEVMEM is not set
    # CONFIG_DEVKMEM is not set
    # CONFIG_MAGIC_SYSRQ is not set
    # CONFIG_BINFMT_MISC is not set
    # CONFIG_COMPAT is not set
    # CONFIG_IA32_EMULATION is not set
    # CONFIG_X86_X32 is not set
    CONFIG_64BIT=y
    CONFIG_SMP=y
    CONFIG_SERIAL_8250=y
    CONFIG_SERIAL_8250_CONSOLE=y
    CONFIG_X86_64=y
    CONFIG_CPU_SUP_INTEL=y
    CONFIG_X86_LOCAL_APIC=y
    CONFIG_X86_IO_APIC=y
    CONFIG_ACPI=y
    CONFIG_PCI=y
    CONFIG_SECURITY=y
    CONFIG_SECURITY_LOCKDOWN_LSM=y
    CONFIG_SECCOMP=y
    CONFIG_NET=y
    CONFIG_INET=y
    CONFIG_PACKET=y
    CONFIG_UNIX=y
    CONFIG_TUN=y
    CONFIG_BINFMT_ELF=y
    CONFIG_ELF_CORE=y
    CONFIG_MMU=y
    CONFIG_KALLSYMS=y
    CONFIG_PROC_FS=y
    CONFIG_SYSFS=y
    CONFIG_CRYPTO=y
    CONFIG_CRYPTO_AES=y
    CONFIG_CRYPTO_SHA256=y
    
    # CRITICAL: Prevent store path embedding
    CONFIG_BUILD_SALT=""
    # CONFIG_MODULE_SIG_ALL is not set
    # CONFIG_DEBUG_INFO is not set
    # CONFIG_IKHEADERS is not set
    CONFIG_STRIP_ASM_SYMS=y
  '';
  
  nativeBuildInputs = with pkgs; [
    bc
    bison
    flex
    gmp
    libmpc
    mpfr
    openssl
    perl
    python3
    rsync
    gnutar
    gzip
    bzip2
    xz
    zstd
    cpio
    elfutils
    zlib
    ncurses
    pkg-config
    pahole
  ];
  
  # CRITICAL: Remove all knowledge of output paths
  preConfigure = ''
    # Kernel build must never know about $out
    export REAL_OUT="$out"
    unset out
    export out=""
    
    # Set up clean, isolated environment
    export TMPDIR="$(mktemp -d)"
    export HOME="$TMPDIR"
    export XDG_CONFIG_HOME="$TMPDIR/.config"
    
    unset nixpkgs
    export NIX_CFLAGS_COMPILE=""
    export NIX_LDFLAGS=""
    export NIX_CFLAGS_COMPILE_BEFORE=""
    export NIX_LDFLAGS_BEFORE=""
    
    # Set reproducible build environment
    export KBUILD_BUILD_HOST="localhost"
    export KBUILD_BUILD_USER="nixbld"  
    export KBUILD_BUILD_TIMESTAMP="1980-01-01T00:00:00"
    export SOURCE_DATE_EPOCH="315532800"
    
    # CRITICAL: Force static module paths that don't reference store
    export INSTALL_MOD_PATH="/lib/modules"
    export MODLIB="/lib/modules/${version}"
    export INSTALL_MOD_STRIP="1"
    
    # Copy in the config
    cp ${kernelConfig} .config
    
    # Make sure config is properly processed
    make olddefconfig
  '';
  
  buildPhase = ''
    # Build with controlled environment to prevent store path leakage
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
      MODLIB="/lib/modules/${version}" \
      INSTALL_MOD_PATH="/lib/modules" \
      KBUILD_BUILD_HOST="localhost" \
      KBUILD_BUILD_USER="nixbld" \
      KBUILD_BUILD_TIMESTAMP="1980-01-01T00:00:00" \
      SOURCE_DATE_EPOCH="315532800" \
      bzImage
  '';
  
  installPhase = ''
    # Restore output path for installation
    export out="$REAL_OUT"
    
    mkdir -p $out
    cp arch/x86/boot/bzImage $out/bzImage
    cp System.map $out/System.map
    cp .config $out/config
    
    # Verify no store paths leaked into the kernel
    if strings $out/bzImage | grep -q "/nix/store"; then
      echo "ERROR: Store paths found in kernel binary:"
      strings $out/bzImage | grep "/nix/store"
      exit 1
    fi
    
    echo "SUCCESS: Clean kernel build with no store path references"
  '';
  
  # Additional verification
  doCheck = true;
  checkPhase = ''
    # Final verification
    if strings arch/x86/boot/bzImage | grep -q "/nix/store"; then
      echo "FAILED: Store paths detected in kernel"
      exit 1
    fi
    echo "PASSED: No store paths in kernel binary"
  '';
  
  meta = with pkgs.lib; {
    description = "Linux kernel built without store path references";
    platforms = platforms.linux;
    license = licenses.gpl2Only;
  };
}
