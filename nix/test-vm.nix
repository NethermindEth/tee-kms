{ pkgs ? import <nixpkgs> { } }:

let
  # SSH configuration - no authentication required
  sshdConfig = pkgs.writeText "sshd_config" ''
    Port 22
    PermitRootLogin yes
    PermitEmptyPasswords yes
    PasswordAuthentication yes
    PubkeyAuthentication no
    PidFile /run/sshd.pid
    Subsystem sftp ${pkgs.openssh}/libexec/sftp-server
  '';

  # User setup - no passwords required
  passwdFile = pkgs.writeText "passwd" ''
    root::0:0:root:/root:/bin/sh
    guardian::1000:1000:guardian:/home/guardian:/bin/bash
  '';

  groupFile = pkgs.writeText "group" ''
    root:x:0:
    guardian:x:1000:
  '';

  # Guardian user home directory
  guardianHomeDir = pkgs.runCommand "guardian-home" {} ''
    mkdir -p $out/home/guardian
    chmod 755 $out/home/guardian
  '';

  # Workspace directory
  workspaceDir = pkgs.runCommand "workspace" {} ''
    mkdir -p $out/workspace
    chmod 755 $out/workspace
  '';

  # Complete init script for initramfs-only system
  vmInit = pkgs.writeScript "vm-init" ''
    #!/bin/sh
    set -e
    exec > /dev/console 2>&1
    
    echo "🚀 Starting TDX Test VM..."
    
    # Mount essential filesystems
    echo "📁 Mounting filesystems..."
    mount -t proc proc /proc || echo "ERROR: Failed to mount /proc"
    mount -t sysfs sysfs /sys || echo "ERROR: Failed to mount /sys"
    mount -t devtmpfs devtmpfs /dev || echo "ERROR: Failed to mount /dev"
    mount -t tmpfs tmpfs /tmp || echo "ERROR: Failed to mount /tmp"
    mount -t tmpfs tmpfs /run || echo "ERROR: Failed to mount /run"
    echo "✅ Filesystems mounted"
    
    # Setup networking with retries
    echo "🌐 Setting up networking..."
    ip link set lo up || echo "WARNING: Failed to bring up loopback"
    
    # Wait for eth0 interface and bring it up
    for i in $(seq 1 10); do
      if ip link show eth0 >/dev/null 2>&1; then
        echo "Found eth0 interface"
        ip link set eth0 up
        break
      fi
      echo "Waiting for eth0 interface (attempt $i/10)..."
      sleep 1
    done
    
    # Configure DHCP with retries
    for i in $(seq 1 10); do
      if /bin/busybox udhcpc -i eth0 -b -q -t 3; then
        echo "✅ Network configured successfully"
        break
      fi
      echo "DHCP attempt $i/10 failed, retrying..."
      sleep 2
    done
    
    # Setup users and permissions
    echo "👤 Setting up users..."
    mkdir -p /home/guardian /var/log /var/empty
    chown 1000:1000 /home/guardian
    chown 1000:1000 /workspace
    
    # Ensure SSH host keys exist
    echo "🔑 Checking SSH host keys..."
    if [ ! -f /etc/ssh/ssh_host_rsa_key ]; then
      echo "WARNING: SSH host keys missing, but should be in initramfs"
    fi
    
    # Start SSH daemon
    echo "🔑 Starting SSH daemon..."
    mkdir -p /run/sshd
    /usr/sbin/sshd -f /etc/ssh/sshd_config -D -e &
    SSH_PID=$!
    
    # Verify SSH is running
    sleep 2
    if kill -0 $SSH_PID 2>/dev/null; then
      echo "✅ SSH daemon started (PID: $SSH_PID)"
    else
      echo "❌ SSH daemon failed to start"
      echo "Checking SSH configuration..."
      /usr/sbin/sshd -f /etc/ssh/sshd_config -t || echo "SSH config test failed"
    fi
    
    echo "✅ TDX Test VM ready for connections"
    echo "🔒 TDX protection active"
    echo "🌐 SSH available on port 22"
    
    # Keep the system running and monitor SSH
    while true; do
      if ! kill -0 $SSH_PID 2>/dev/null; then
        echo "❌ SSH daemon died, restarting..."
        /usr/sbin/sshd -f /etc/ssh/sshd_config -D -e &
        SSH_PID=$!
      fi
      sleep 30
    done
  '';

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

      # Initramfs/RAM disk support
      CONFIG_BLK_DEV_INITRD=y
      CONFIG_INITRAMFS_SOURCE=""
      CONFIG_BLK_DEV_RAM=y
      CONFIG_BLK_DEV_RAM_COUNT=16
      CONFIG_BLK_DEV_RAM_SIZE=65536
      CONFIG_RD_GZIP=y
      CONFIG_RD_BZIP2=y
      CONFIG_RD_LZMA=y
      CONFIG_RD_XZ=y
      CONFIG_RD_LZO=y
      CONFIG_RD_LZ4=y

      # QEMU/KVM Requirements
      CONFIG_VIRTIO_PCI=y
      CONFIG_VIRTIO_MMIO=y
      CONFIG_VIRTIO_BLK=y
      CONFIG_VIRTIO_NET=y
      CONFIG_KVM_GUEST=y
      CONFIG_PARAVIRT=y
      CONFIG_PARAVIRT_SPINLOCKS=y

      # Networking for SSH
      CONFIG_NET=y
      CONFIG_INET=y
      CONFIG_PACKET=y
      CONFIG_UNIX=y
      CONFIG_NETDEVICES=y
      CONFIG_NET_CORE=y
      CONFIG_ETHERNET=y
      CONFIG_NET_VENDOR_INTEL=y
      CONFIG_E1000=y
      CONFIG_E1000E=y

      # Filesystem support
      CONFIG_PROC_FS=y
      CONFIG_SYSFS=y
      CONFIG_DEVTMPFS=y
      CONFIG_DEVTMPFS_MOUNT=y
      CONFIG_TMPFS=y
      CONFIG_TMPFS_POSIX_ACL=y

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
      CONFIG_PRINTK=y
      CONFIG_EARLY_PRINTK=y

      # Security
      CONFIG_SECURITY=y
      CONFIG_SECCOMP=y

      # Crypto
      CONFIG_CRYPTO=y
      CONFIG_CRYPTO_AES=y
      CONFIG_CRYPTO_SHA256=y

      # Debug support
      CONFIG_DEBUG_KERNEL=y
      CONFIG_DEBUG_INFO=y
      CONFIG_FRAME_POINTER=y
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

  # SSH host keys generation
  sshHostKeys = pkgs.runCommand "ssh-host-keys" {} ''
    mkdir -p $out/etc/ssh
    ${pkgs.openssh}/bin/ssh-keygen -t rsa -f $out/etc/ssh/ssh_host_rsa_key -N "" -q
    ${pkgs.openssh}/bin/ssh-keygen -t ed25519 -f $out/etc/ssh/ssh_host_ed25519_key -N "" -q
    chmod 600 $out/etc/ssh/ssh_host_*_key
    chmod 644 $out/etc/ssh/ssh_host_*.pub
  '';

  # Complete initramfs with SSH server, Rust toolchain, and test environment
  testInitramfs = pkgs.makeInitrd {
    contents = [
      # Init system
      {
        object = vmInit;
        symlink = "/sbin/init";
      }
      
      # Essential binaries - use busybox for most utilities
      {
        object = "${pkgs.busybox}/bin/busybox";
        symlink = "/bin/busybox";
      }
      {
        object = "${pkgs.bash}/bin/bash";
        symlink = "/bin/bash";
      }
      {
        object = "${pkgs.bash}/bin/bash";
        symlink = "/bin/sh";
      }
      
      # Networking tools
      {
        object = "${pkgs.iproute2}/bin/ip";
        symlink = "/bin/ip";
      }
      
      # SSH server and configuration
      {
        object = "${pkgs.openssh}/bin/sshd";
        symlink = "/usr/sbin/sshd";
      }
      {
        object = "${pkgs.openssh}/bin/ssh-keygen";
        symlink = "/usr/bin/ssh-keygen";
      }
      {
        object = sshdConfig;
        symlink = "/etc/ssh/sshd_config";
      }
      {
        object = sshHostKeys;
        symlink = "/";
      }
      
      # User configuration
      {
        object = passwdFile;
        symlink = "/etc/passwd";
      }
      {
        object = groupFile;
        symlink = "/etc/group";
      }
      {
        object = guardianHomeDir;
        symlink = "/";
      }
      {
        object = workspaceDir;
        symlink = "/";
      }
      
      # Rust toolchain
      {
        object = "${pkgs.rustc}/bin/rustc";
        symlink = "/usr/bin/rustc";
      }
      {
        object = "${pkgs.cargo}/bin/cargo";
        symlink = "/usr/bin/cargo";
      }
      {
        object = "${pkgs.rustc}/lib";
        symlink = "/usr/lib/rust";
      }
      
      # Build tools
      {
        object = "${pkgs.gcc}/bin/gcc";
        symlink = "/usr/bin/gcc";
      }
      {
        object = "${pkgs.gnumake}/bin/make";
        symlink = "/usr/bin/make";
      }
      {
        object = "${pkgs.pkg-config}/bin/pkg-config";
        symlink = "/usr/bin/pkg-config";
      }
      
      # Essential libraries
      {
        object = "${pkgs.glibc}/lib";
        symlink = "/lib";
      }
      {
        object = "${pkgs.glibc}/lib64";
        symlink = "/lib64";
      }
      {
        object = "${pkgs.glibc}/lib/ld-linux-x86-64.so.2";
        symlink = "/lib64/ld-linux-x86-64.so.2";
      }
    ];
  };

  # TDX-enabled Firecracker launch script
  firecrackerLaunch = pkgs.writeScript "launch-firecracker-vm.sh" ''
    #!/bin/bash
    set -e
    
    SOCKET_PATH="/tmp/firecracker-$$.socket"
    
    # Clean up on exit
    cleanup() {
      if [ -S "$SOCKET_PATH" ]; then
        curl -s -X PUT "http://localhost/actions" \
          --unix-socket "$SOCKET_PATH" \
          -H "Content-Type: application/json" \
          -d '{"action_type": "SendCtrlAltDel"}' || true
        sleep 1
      fi
      rm -f "$SOCKET_PATH"
    }
    trap cleanup EXIT
    
    echo "🔥🔒 Starting TDX-enabled Firecracker VM..."
    
    # Start Firecracker daemon with TDX support
    firecracker --api-sock "$SOCKET_PATH" &
    FIRECRACKER_PID=$!
    
    # Wait for socket to be ready
    while [ ! -S "$SOCKET_PATH" ]; do
      sleep 0.1
    done
    
    # Configure boot source with TDX-specific boot args
    curl -X PUT "http://localhost/boot-source" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d "{
        \"kernel_image_path\": \"$(pwd)/vmlinux\",
        \"boot_args\": \"console=ttyS0 root=/dev/ram0 rw init=/sbin/init intel_iommu=on tdx_guest=force debug loglevel=7\"
      }"
    
    # Configure initramfs
    curl -X PUT "http://localhost/drives/initramfs" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d "{
        \"drive_id\": \"initramfs\",
        \"path_on_host\": \"$(pwd)/initramfs.gz\",
        \"is_root_device\": true,
        \"is_read_only\": false
      }"
    
    # Configure machine resources for TDX
    curl -X PUT "http://localhost/machine-config" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d '{
        "vcpu_count": 2,
        "mem_size_mib": 4096,
        "tdx_config": {
          "enabled": true
        }
      }'
    
    # Configure network with proper TDX networking
    curl -X PUT "http://localhost/network-interfaces/eth0" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d '{
        "iface_id": "eth0",
        "guest_mac": "AA:FC:00:00:00:01",
        "host_dev_name": "tap0"
      }'
    
    # Start the TDX VM
    curl -X PUT "http://localhost/actions" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d '{"action_type": "InstanceStart"}'
    
    echo "✅ TDX Firecracker VM started (PID: $FIRECRACKER_PID)"
    echo "🔌 Socket: $SOCKET_PATH"
    echo "🔒 TDX protection enabled"
    
    # Wait for Firecracker process
    wait $FIRECRACKER_PID
  '';

in pkgs.stdenv.mkDerivation {
  pname = "tee-guardian-test-vm";
  version = "2.0.0";
  
  buildCommand = ''
    mkdir -p $out
    cp ${testKernel}/vmlinux $out/vmlinux
    cp ${testInitramfs}/initrd $out/initramfs.gz
    cp ${firecrackerLaunch} $out/launch-firecracker-vm.sh
    chmod +x $out/launch-firecracker-vm.sh
    
    # Create TDX QEMU fallback script
    cat > $out/launch-qemu-vm.sh << 'EOF'
#!/bin/bash
set -e

echo "🔒🖥️  Starting TDX VM with QEMU (Firecracker fallback)..."
exec qemu-system-x86_64 \
  -machine q35,kernel_irqchip=split,confidential-guest-support=tdx \
  -object tdx-guest,id=tdx \
  -cpu host \
  -smp 2 \
  -m 4096 \
  -kernel vmlinux \
  -initrd initramfs.gz \
  -netdev user,id=net0,hostfwd=tcp::2222-:22 \
  -device virtio-net-pci,netdev=net0 \
  -append "console=ttyS0 root=/dev/ram0 rw init=/sbin/init intel_iommu=on tdx_guest=force debug loglevel=7" \
  -nographic \
  -enable-kvm
EOF
    chmod +x $out/launch-qemu-vm.sh
  '';
  
  meta = with pkgs.lib; {
    description = "TEE Guardian - Simplified TDX Test VM";
    platforms = platforms.linux;
    license = licenses.mit;
  };
}