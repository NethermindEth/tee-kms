{ pkgs ? import <nixpkgs> { }, workspacePath ? null }:

let
  # Rust toolchain for testing
  rustToolchain = pkgs.buildEnv {
    name = "rust-test-tools";
    paths = with pkgs; [
      rustc
      cargo
      gcc
      glibc.dev
      pkg-config
      openssl.dev
      git
    ];
  };

  # Test init script that sets up overlay and runs tests
  testInit = pkgs.writeScript "test-init" ''
    #!/bin/sh
    set -e
    
    # Mount basic filesystems
    mount -t proc proc /proc
    mount -t sysfs sysfs /sys
    mount -t devtmpfs devtmpfs /dev
    mount -t tmpfs tmpfs /tmp
    
    # Create overlay directories
    mkdir -p /tmp/{upper,work,workspace}
    
    # Mount overlay filesystem for writable workspace
    mount -t overlay overlay \
      -o lowerdir=/workspace-base,upperdir=/tmp/upper,workdir=/tmp/work \
      /tmp/workspace
    
    # Set up environment
    export PATH="${rustToolchain}/bin:$PATH"
    export CARGO_HOME=/tmp/.cargo
    export RUSTUP_HOME=/tmp/.rustup
    
    # Change to workspace
    cd /tmp/workspace
    
    # Run cargo test with TDX hardware access
    echo "Running Rust unit tests in TDX environment..."
    cargo test --workspace
    
    # Exit with test result
    echo "Tests completed"
    sync
    halt -f
  '';

  # Base workspace with actual project code or placeholder
  workspaceBase = if workspacePath != null then
    pkgs.runCommand "workspace-base" {} ''
      mkdir -p $out
      cp -r ${workspacePath}/* $out/
      # Ensure we have a clean build environment
      rm -rf $out/target $out/.git 2>/dev/null || true
    ''
  else
    pkgs.runCommand "workspace-base" {} ''
      mkdir -p $out
      # This will be overlaid with actual synced code
      echo "# Placeholder workspace" > $out/README.md
    '';

  # Test initramfs with overlay support
  testInitramfs = pkgs.makeInitrd {
    contents = [
      {
        object = testInit;
        symlink = "/init";
      }
      {
        object = workspaceBase;
        symlink = "/workspace-base";
      }
      {
        object = "${pkgs.busybox}/bin/busybox";
        symlink = "/bin/sh";
      }
      {
        object = "${pkgs.util-linux}/bin/mount";
        symlink = "/bin/mount";
      }
      {
        object = "${pkgs.util-linux}/bin/halt";
        symlink = "/bin/halt";
      }
    ];
  };

in pkgs.stdenv.mkDerivation rec {
  pname = "tee-guardian-test-system";
  version = "6.15.4";
  
  src = pkgs.fetchurl {
    url = "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-${version}.tar.xz";
    sha256 = "sha256-Dq/WJ7YC9Y1zkX0A5PwxlroYy6Z99plaQqp0dE2O+hY=";
  };
  
  # Simple kernel config for TDX testing
  kernelConfig = pkgs.writeText "test-kernel-config" ''
    # TDX Requirements
    CONFIG_INTEL_TDX_GUEST=y
    CONFIG_TDX_GUEST_DRIVER=y
    CONFIG_CC_PLATFORM=y
    CONFIG_ARCH_HAS_CC_PLATFORM=y

    # Firecracker Requirements
    CONFIG_VIRTIO_MMIO=y
    CONFIG_VIRTIO_BLK=y
    CONFIG_VIRTIO_NET=y
    CONFIG_BLK_DEV_INITRD=y
    CONFIG_KVM_GUEST=y

    # Basic x86-64
    CONFIG_64BIT=y
    CONFIG_SMP=y
    CONFIG_X86_64=y
    CONFIG_CPU_SUP_INTEL=y
    CONFIG_X86_LOCAL_APIC=y
    CONFIG_X86_IO_APIC=y

    # Platform
    CONFIG_ACPI=y
    CONFIG_PCI=y
    CONFIG_SERIAL_8250=y
    CONFIG_SERIAL_8250_CONSOLE=y

    # Network
    CONFIG_NET=y
    CONFIG_INET=y
    CONFIG_PACKET=y
    CONFIG_UNIX=y

    # Filesystems
    CONFIG_BINFMT_ELF=y
    CONFIG_ELF_CORE=y
    CONFIG_MMU=y
    CONFIG_PROC_FS=y
    CONFIG_SYSFS=y
    CONFIG_DEVTMPFS=y
    CONFIG_DEVTMPFS_MOUNT=y
    CONFIG_TMPFS=y
    CONFIG_OVERLAY_FS=y
    CONFIG_EXT4_FS=y

    # Crypto
    CONFIG_CRYPTO=y
  '';
  
  nativeBuildInputs = with pkgs; [
    bc
    bison
    flex
    openssl
    perl
    python3
    cpio
    elfutils
    ncurses
    pkg-config
  ];
  
  preConfigure = ''
    cp ${kernelConfig} .config
    make olddefconfig
  '';
  
  buildPhase = ''
    make -j$(nproc) bzImage
  '';

  installPhase = ''
    mkdir -p $out
    # Copy uncompressed kernel for Firecracker
    cp vmlinux $out/test-kernel
    # Also copy compressed kernel for QEMU
    cp arch/x86/boot/bzImage $out/test-kernel-compressed
    cp ${testInitramfs}/initrd $out/test-initramfs.gz
  '';
  
  meta = with pkgs.lib; {
    description = "TEE Guardian - TDX Test Environment";
    platforms = platforms.linux;
    license = licenses.gpl2Only;
  };
}