{ pkgs ? import <nixpkgs> { } }:

let
  # Build TEE Guardian as a single static binary
  teeGuardian = pkgs.pkgsStatic.rustPlatform.buildRustPackage rec {
    pname = "tee-guardian";
    version = "0.1.0";
    
    src = pkgs.lib.cleanSource ../.;
    
    cargoLock = {
      lockFile = ../Cargo.lock;
    };
    
    # Build entire workspace as monolithic binary
    cargoBuildFlags = [ "--bin" "verification" ];
    
    nativeBuildInputs = with pkgs; [
      pkg-config
    ];
    
    buildInputs = with pkgs.pkgsStatic; [
      openssl
    ];
    
    # Skip tests - already run in CI
    doCheck = false;
    
    # Parallel compilation and static linking
    CARGO_BUILD_JOBS = "$NIX_BUILD_CORES";
    RUSTFLAGS = "-C target-cpu=x86-64 -C link-arg=-static";
    PKG_CONFIG_ALL_STATIC = "1";
    OPENSSL_STATIC = "1";
    
    meta = with pkgs.lib; {
      description = "TEE Guardian - Minimal TDX service";
      license = licenses.mit;
      platforms = platforms.linux;
    };
  };

  # No busybox - TEE Guardian handles init directly
  initramfs = pkgs.makeInitrd {
    contents = [
      {
        object = "${teeGuardian}/bin/verification";
        symlink = "/init";
      }
    ];
  };

in pkgs.stdenv.mkDerivation rec {
  pname = "tee-guardian-system";
  version = "6.15.4";
  
  src = pkgs.fetchurl {
    url = "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-${version}.tar.xz";
    sha256 = "sha256-Dq/WJ7YC9Y1zkX0A5PwxlroYy6Z99plaQqp0dE2O+hY=";
  };
  
  # Minimal Firecracker + TDX kernel config (42 lines vs 145+)
  kernelConfig = pkgs.writeText "kernel-config" ''
    # TDX Requirements
    CONFIG_INTEL_TDX_GUEST=y
    CONFIG_TDX_GUEST_DRIVER=y
    CONFIG_CC_PLATFORM=y
    CONFIG_ARCH_HAS_CC_PLATFORM=y

    # Firecracker Critical Requirements
    CONFIG_VIRTIO_MMIO=y
    CONFIG_VIRTIO_BLK=y
    CONFIG_VIRTIO_NET=y
    CONFIG_BLK_DEV_INITRD=y
    CONFIG_KVM_GUEST=y

    # Essential x86-64
    CONFIG_64BIT=y
    CONFIG_SMP=y
    CONFIG_X86_64=y
    CONFIG_CPU_SUP_INTEL=y
    CONFIG_X86_LOCAL_APIC=y
    CONFIG_X86_IO_APIC=y

    # Platform Minimal
    CONFIG_ACPI=y
    CONFIG_PCI=y
    CONFIG_SERIAL_8250=y
    CONFIG_SERIAL_8250_CONSOLE=y

    # Security Essentials
    CONFIG_SECURITY=y
    CONFIG_SECURITY_LOCKDOWN_LSM=y
    CONFIG_SECCOMP=y
    CONFIG_RETPOLINE=y

    # Network Minimal
    CONFIG_NET=y
    CONFIG_INET=y
    CONFIG_PACKET=y
    CONFIG_UNIX=y

    # Filesystem Minimal
    CONFIG_BINFMT_ELF=y
    CONFIG_ELF_CORE=y
    CONFIG_MMU=y
    CONFIG_PROC_FS=y
    CONFIG_SYSFS=y

    # Crypto Minimal
    CONFIG_CRYPTO=y
    CONFIG_CRYPTO_AES=y
    CONFIG_CRYPTO_SHA256=y

    # Build Control
    CONFIG_BUILD_SALT=""
    # CONFIG_MODULES is not set
    # CONFIG_DEBUG_INFO is not set
    CONFIG_STRIP_ASM_SYMS=y
  '';
  
  nativeBuildInputs = with pkgs; [ bc bison flex openssl perl ];
  
  buildPhase = ''
    cp ${kernelConfig} .config
    make olddefconfig
    make -j$(nproc) bzImage
  '';

  installPhase = ''
    mkdir -p $out
    cp arch/x86/boot/bzImage $out/
    cp ${initramfs}/initrd $out/initramfs.gz
  '';
  
  meta = with pkgs.lib; {
    description = "TEE Guardian - Minimal TDX system";
    longDescription = ''
      Minimal TDX system with:
      - Linux 6.15.4 kernel (42 config options)
      - Single static TEE Guardian binary
      - Firecracker optimized
      - No busybox dependencies
    '';
    platforms = platforms.linux;
    license = licenses.gpl2Only;
  };
}
