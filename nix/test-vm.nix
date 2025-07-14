{ pkgs ? import <nixpkgs> { } }:

let
  # SSH key for test VM access
  sshKey = pkgs.writeText "test-vm-key.pub" ''
    ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQC7... test-vm@localhost
  '';

  # Simple init script for persistent test VM
  vmInit = pkgs.writeScript "vm-init" ''
    #!/bin/sh
    set -e
    
    # Mount basic filesystems
    mount -t proc proc /proc
    mount -t sysfs sysfs /sys
    mount -t devtmpfs devtmpfs /dev
    mount -t tmpfs tmpfs /tmp
    
    # Mount persistent root filesystem
    mkdir -p /mnt/root
    mount /dev/vda1 /mnt/root
    
    # Switch to persistent root
    cd /mnt/root
    mount --move /proc proc/
    mount --move /sys sys/
    mount --move /dev dev/
    mount --move /tmp tmp/
    
    # Chroot into persistent system
    exec chroot . /sbin/init
  '';

  # Create test VM root filesystem with development tools (QEMU TDX approach)
  testRootfs = pkgs.writeText "tdx-test-rootfs-placeholder" "# TDX rootfs placeholder - will be created at runtime";

  # TDX-enabled kernel for test VM
  testKernel = pkgs.stdenv.mkDerivation rec {
    pname = "tdx-test-kernel";
    version = "6.15.4";
    
    src = pkgs.fetchurl {
      url = "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-${version}.tar.xz";
      sha256 = "sha256-Dq/WJ7YC9Y1zkX0A5PwxlroYy6Z99plaQqp0dE2O+hY=";
    };
    
    kernelConfig = pkgs.writeText "test-kernel-config" ''
      # TDX Guest Requirements
      CONFIG_INTEL_TDX_GUEST=y
      CONFIG_TDX_GUEST_DRIVER=y
      CONFIG_CC_PLATFORM=y
      CONFIG_ARCH_HAS_CC_PLATFORM=y
      CONFIG_CONFIDENTIAL_COMPUTING=y

      # QEMU/KVM Requirements
      CONFIG_VIRTIO_PCI=y
      CONFIG_VIRTIO_MMIO=y
      CONFIG_VIRTIO_BLK=y
      CONFIG_VIRTIO_NET=y
      CONFIG_BLK_DEV_INITRD=y
      CONFIG_KVM_GUEST=y
      CONFIG_PARAVIRT=y

      # Networking for SSH
      CONFIG_NET=y
      CONFIG_INET=y
      CONFIG_PACKET=y
      CONFIG_UNIX=y
      CONFIG_NETDEVICES=y
      CONFIG_NET_CORE=y
      CONFIG_ETHERNET=y

      # Filesystem support
      CONFIG_EXT4_FS=y
      CONFIG_EXT4_FS_POSIX_ACL=y
      CONFIG_EXT4_FS_SECURITY=y
      CONFIG_PROC_FS=y
      CONFIG_SYSFS=y
      CONFIG_DEVTMPFS=y
      CONFIG_DEVTMPFS_MOUNT=y
      CONFIG_TMPFS=y

      # Essential x86-64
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

      # Security
      CONFIG_SECURITY=y
      CONFIG_SECCOMP=y

      # Crypto
      CONFIG_CRYPTO=y
      CONFIG_CRYPTO_AES=y
      CONFIG_CRYPTO_SHA256=y
    '';
    
    nativeBuildInputs = with pkgs; [
      bc bison flex openssl perl python3 cpio elfutils ncurses pkg-config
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
      cp arch/x86/boot/bzImage $out/vmlinux
    '';
  };

  # Minimal initramfs for test VM boot
  testInitramfs = pkgs.makeInitrd {
    contents = [
      {
        object = vmInit;
        symlink = "/init";
      }
      {
        object = "${pkgs.busybox}/bin/busybox";
        symlink = "/bin/sh";
      }
      {
        object = "${pkgs.util-linux}/bin/mount";
        symlink = "/bin/mount";
      }
    ];
  };

in pkgs.stdenv.mkDerivation {
  pname = "tee-guardian-test-vm";
  version = "1.0.0";
  
  buildCommand = ''
    mkdir -p $out
    cp ${testKernel}/vmlinux $out/vmlinux
    cp ${testInitramfs}/initrd $out/initramfs.gz
    cp ${testRootfs} $out/rootfs.img
    
    # Create QEMU launch script for TDX (with fallback for non-TDX systems)
    cat > $out/launch-tdx-vm.sh << 'EOF'
#!/bin/bash
set -e

# TDX VM launch script using QEMU with TDX support
# Falls back to regular KVM if TDX is not available
if qemu-system-x86_64 -machine help | grep -q "confidential-guest-support"; then
  echo "🔒 Starting with TDX support..."
  exec qemu-system-x86_64 \
    -machine q35,kernel_irqchip=split \
    -cpu host \
    -smp 2 \
    -m 2048 \
    -object tdx-guest,id=tdx \
    -machine confidential-guest-support=tdx \
    -kernel vmlinux \
    -initrd initramfs.gz \
    -drive file=rootfs.img,if=virtio,format=raw \
    -netdev user,id=net0,hostfwd=tcp::2222-:22 \
    -device virtio-net-pci,netdev=net0 \
    -append "console=ttyS0 root=/dev/vda rw init=/sbin/init" \
    -nographic \
    -enable-kvm
else
  echo "⚠️  TDX not available, falling back to regular KVM..."
  exec qemu-system-x86_64 \
    -machine q35 \
    -cpu host \
    -smp 2 \
    -m 2048 \
    -kernel vmlinux \
    -initrd initramfs.gz \
    -drive file=rootfs.img,if=virtio,format=raw \
    -netdev user,id=net0,hostfwd=tcp::2222-:22 \
    -device virtio-net-pci,netdev=net0 \
    -append "console=ttyS0 root=/dev/vda rw init=/sbin/init" \
    -nographic \
    -enable-kvm
fi
EOF
    chmod +x $out/launch-tdx-vm.sh
  '';
  
  meta = with pkgs.lib; {
    description = "TEE Guardian - TDX Test VM";
    platforms = platforms.linux;
    license = licenses.mit;
  };
}