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

  # Create test VM root filesystem with development tools
  testRootfs = pkgs.vmTools.runInLinuxVM (
    pkgs.runCommand "test-rootfs" {
      memSize = 2048;
      preVM = ''
        mkdir -p $TMPDIR/xchg
        cd $TMPDIR/xchg
        ${pkgs.coreutils}/bin/truncate -s 4G rootfs.img
        ${pkgs.e2fsprogs}/bin/mkfs.ext4 -F rootfs.img
      '';
      buildInputs = [ pkgs.e2fsprogs pkgs.util-linux pkgs.coreutils ];
    } ''
      # Mount the filesystem
      mkdir -p /mnt/rootfs
      mount -o loop $TMPDIR/xchg/rootfs.img /mnt/rootfs
      
      # Install base system
      mkdir -p /mnt/rootfs/{bin,sbin,etc,var,tmp,home,root,usr,lib,lib64,dev,proc,sys}
      mkdir -p /mnt/rootfs/etc/{ssh,systemd/system}
      mkdir -p /mnt/rootfs/var/{log,lib/systemd}
      mkdir -p /mnt/rootfs/home/guardian
      mkdir -p /mnt/rootfs/workspace
      
      # Copy essential binaries
      cp -r ${pkgs.busybox}/bin/* /mnt/rootfs/bin/
      cp -r ${pkgs.openssh}/bin/* /mnt/rootfs/bin/
      cp -r ${pkgs.openssh}/sbin/* /mnt/rootfs/sbin/
      cp -r ${pkgs.systemd}/bin/systemd* /mnt/rootfs/bin/
      cp -r ${pkgs.systemd}/lib/systemd /mnt/rootfs/lib/
      
      # Copy Rust development toolchain
      mkdir -p /mnt/rootfs/usr/local
      cp -r ${pkgs.rustc} /mnt/rootfs/usr/local/rustc
      cp -r ${pkgs.cargo} /mnt/rootfs/usr/local/cargo
      cp -r ${pkgs.gcc} /mnt/rootfs/usr/local/gcc
      cp -r ${pkgs.pkg-config} /mnt/rootfs/usr/local/pkg-config
      
      # Copy essential libraries
      cp -r ${pkgs.glibc}/lib/* /mnt/rootfs/lib/
      cp -r ${pkgs.openssl.out}/lib/* /mnt/rootfs/lib/
      cp -r ${pkgs.glibc.dev}/include /mnt/rootfs/usr/
      
      # Create symlinks for development tools
      ln -sf /bin/busybox /mnt/rootfs/bin/sh
      ln -sf /bin/busybox /mnt/rootfs/bin/ls
      ln -sf /bin/busybox /mnt/rootfs/bin/cat
      ln -sf /bin/busybox /mnt/rootfs/bin/mkdir
      ln -sf /bin/busybox /mnt/rootfs/bin/mount
      ln -sf /usr/local/rustc/bin/rustc /mnt/rootfs/bin/rustc
      ln -sf /usr/local/cargo/bin/cargo /mnt/rootfs/bin/cargo
      ln -sf /usr/local/gcc/bin/gcc /mnt/rootfs/bin/gcc
      ln -sf /usr/local/pkg-config/bin/pkg-config /mnt/rootfs/bin/pkg-config
      
      # Configure SSH
      cat > /mnt/rootfs/etc/ssh/sshd_config << 'EOF'
Port 22
PermitRootLogin yes
PasswordAuthentication no
PubkeyAuthentication yes
AuthorizedKeysFile /home/guardian/.ssh/authorized_keys
Subsystem sftp internal-sftp
EOF
      
      # Create guardian user
      echo "guardian:x:1000:1000:Guardian User:/home/guardian:/bin/sh" >> /mnt/rootfs/etc/passwd
      echo "guardian:x:1000:" >> /mnt/rootfs/etc/group
      
      # Set up SSH keys
      mkdir -p /mnt/rootfs/home/guardian/.ssh
      cp ${sshKey} /mnt/rootfs/home/guardian/.ssh/authorized_keys
      chmod 700 /mnt/rootfs/home/guardian/.ssh
      chmod 600 /mnt/rootfs/home/guardian/.ssh/authorized_keys
      
      # Create systemd service for SSH
      cat > /mnt/rootfs/etc/systemd/system/sshd.service << 'EOF'
[Unit]
Description=OpenSSH Daemon
After=network.target

[Service]
Type=forking
ExecStart=/sbin/sshd
ExecReload=/bin/kill -HUP $MAINPID
KillMode=process
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF
      
      # Create init script
      cat > /mnt/rootfs/sbin/init << 'EOF'
#!/bin/sh
set -e

# Set up environment for development
export PATH="/bin:/sbin:/usr/local/rustc/bin:/usr/local/cargo/bin:/usr/local/gcc/bin:/usr/local/pkg-config/bin:$PATH"
export CARGO_HOME=/home/guardian/.cargo
export RUSTUP_HOME=/home/guardian/.rustup

# Start systemd
exec /lib/systemd/systemd
EOF
      chmod +x /mnt/rootfs/sbin/init
      
      # Set ownership
      chown -R 1000:1000 /mnt/rootfs/home/guardian
      chown -R 1000:1000 /mnt/rootfs/workspace
      
      # Unmount and copy result
      umount /mnt/rootfs
      cp $TMPDIR/xchg/rootfs.img $out
    ''
  );

  # TDX-enabled kernel for test VM
  testKernel = pkgs.stdenv.mkDerivation rec {
    pname = "tdx-test-kernel";
    version = "6.15.4";
    
    src = pkgs.fetchurl {
      url = "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-${version}.tar.xz";
      sha256 = "sha256-Dq/WJ7YC9Y1zkX0A5PwxlroYy6Z99plaQqp0dE2O+hY=";
    };
    
    kernelConfig = pkgs.writeText "test-kernel-config" ''
      # TDX Requirements
      CONFIG_INTEL_TDX_GUEST=y
      CONFIG_TDX_GUEST_DRIVER=y
      CONFIG_CC_PLATFORM=y
      CONFIG_ARCH_HAS_CC_PLATFORM=y

      # Firecracker + Networking
      CONFIG_VIRTIO_MMIO=y
      CONFIG_VIRTIO_BLK=y
      CONFIG_VIRTIO_NET=y
      CONFIG_BLK_DEV_INITRD=y
      CONFIG_KVM_GUEST=y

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
    
    # Create VM configuration
    cat > $out/vm-config.json << 'EOF'
{
  "boot-source": {
    "kernel_image_path": "vmlinux",
    "initrd_path": "initramfs.gz", 
    "boot_args": "console=ttyS0 reboot=k panic=1 root=/dev/vda1 init=/sbin/init"
  },
  "drives": [
    {
      "drive_id": "rootfs",
      "path_on_host": "rootfs.img",
      "is_root_device": true,
      "is_read_only": false
    }
  ],
  "network-interfaces": [
    {
      "iface_id": "eth0",
      "guest_mac": "AA:FC:00:00:00:01",
      "host_dev_name": "tap0"
    }
  ],
  "machine-config": {
    "vcpu_count": 2,
    "mem_size_mib": 2048
  }
}
EOF
  '';
  
  meta = with pkgs.lib; {
    description = "TEE Guardian - TDX Test VM";
    platforms = platforms.linux;
    license = licenses.mit;
  };
}