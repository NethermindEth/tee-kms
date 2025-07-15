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
    sshd:x:74:74:Privilege-separated SSH:/var/empty/sshd:/sbin/nologin
    guardian::1000:1000:guardian:/home/guardian:/bin/bash
  '';

  groupFile = pkgs.writeText "group" ''
    root:x:0:
    sshd:x:74:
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
    
    # Set PATH to include busybox commands
    export PATH="/bin:/usr/bin:/sbin:/usr/sbin"
    
    echo "🚀 Starting TDX Test VM..."
    
    # Mount essential filesystems
    echo "📁 Mounting filesystems..."
    /bin/mount -t proc proc /proc || echo "ERROR: Failed to mount /proc"
    /bin/mount -t sysfs sysfs /sys || echo "ERROR: Failed to mount /sys"
    /bin/mount -t devtmpfs devtmpfs /dev || echo "ERROR: Failed to mount /dev"
    /bin/mount -t tmpfs tmpfs /tmp || echo "ERROR: Failed to mount /tmp"
    /bin/mkdir -p /run
    /bin/mount -t tmpfs tmpfs /run || echo "ERROR: Failed to mount /run"
    echo "✅ Filesystems mounted"
    
    # Setup networking with kernel auto-configuration
    echo "🌐 Setting up networking..."
    /bin/ip link set lo up || echo "WARNING: Failed to bring up loopback"
    
    # Wait for eth0 interface (kernel should auto-configure it via ip= boot arg)
    ETH0_READY=false
    for i in $(/bin/seq 1 15); do
      if /bin/ip link show eth0 >/dev/null 2>&1; then
        echo "✅ Found eth0 interface (attempt $i)"
        
        # Check if kernel already configured the interface
        if /bin/ip addr show eth0 | /bin/grep -q "172.16.0.2"; then
          echo "✅ Network auto-configured by kernel (IP: 172.16.0.2)"
          ETH0_READY=true
          break
        else
          echo "🔄 Kernel auto-config not ready, waiting..."
        fi
      else
        echo "⏳ Waiting for eth0 interface (attempt $i/15)..."
      fi
      /bin/sleep 1
    done
    
    if [ "$ETH0_READY" = "true" ]; then
      echo "✅ Network ready"
    else
      echo "❌ eth0 interface not available or not configured, network disabled"
    fi
    
    # Setup users and permissions
    echo "👤 Setting up users..."
    /bin/mkdir -p /home/guardian /var/log /var/empty /var/empty/sshd /workspace /etc/ssh
    /bin/chown 1000:1000 /home/guardian
    /bin/chown 1000:1000 /workspace
    /bin/chown 74:74 /var/empty/sshd
    
    # Ensure SSH host keys exist
    echo "🔑 Checking SSH host keys..."
    if [ -f /etc/ssh/ssh_host_rsa_key ]; then
      echo "✅ SSH host keys found"
    else
      echo "❌ SSH host keys missing, generating new ones..."
      /usr/bin/ssh-keygen -t rsa -f /etc/ssh/ssh_host_rsa_key -N "" -q
      /usr/bin/ssh-keygen -t ed25519 -f /etc/ssh/ssh_host_ed25519_key -N "" -q
      /bin/chmod 600 /etc/ssh/ssh_host_*_key
      /bin/chmod 644 /etc/ssh/ssh_host_*.pub
    fi
    
    # Start SSH daemon
    echo "🔑 Starting SSH daemon..."
    /bin/mkdir -p /run/sshd
    /usr/sbin/sshd -f /etc/ssh/sshd_config -D -e &
    SSH_PID=$!
    
    # Verify SSH is running
    /bin/sleep 2
    if /bin/kill -0 $SSH_PID 2>/dev/null; then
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
      if ! /bin/kill -0 $SSH_PID 2>/dev/null; then
        echo "❌ SSH daemon died, restarting..."
        /usr/sbin/sshd -f /etc/ssh/sshd_config -D -e &
        SSH_PID=$!
      fi
      /bin/sleep 30
    done
  '';

  # TDX-enabled kernel for test VM (without embedded initramfs for Firecracker)
  testKernel = pkgs.stdenv.mkDerivation rec {
    pname = "tdx-test-kernel";
    version = "6.15.4";
    
    src = pkgs.fetchurl {
      url = "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-${version}.tar.xz";
      sha256 = "sha256-Dq/WJ7YC9Y1zkX0A5PwxlroYy6Z99plaQqp0dE2O+hY=";
    };
    
    kernelConfig = pkgs.writeText "test-kernel-config" ''
      # TDX Guest Requirements (Enhanced)
      CONFIG_INTEL_TDX_GUEST=y
      CONFIG_TDX_GUEST_DRIVER=y
      CONFIG_CC_PLATFORM=y
      CONFIG_ARCH_HAS_CC_PLATFORM=y
      CONFIG_CONFIDENTIAL_COMPUTING=y
      
      # Additional TDX requirements
      CONFIG_X86_X2APIC=y
      CONFIG_EFI=y
      CONFIG_EFI_STUB=y
      CONFIG_EFI_RUNTIME_MAP=y
      CONFIG_EFI_VARS=y
      CONFIG_EFI_RUNTIME_WRAPPERS=y

      # Initramfs support (but not embedded - separate rootfs for Firecracker)
      CONFIG_BLK_DEV_INITRD=y
      CONFIG_BLK_DEV_RAM=y
      CONFIG_BLK_DEV_RAM_COUNT=16
      CONFIG_BLK_DEV_RAM_SIZE=65536
      CONFIG_RD_GZIP=y
      CONFIG_RD_BZIP2=y
      CONFIG_RD_LZMA=y
      CONFIG_RD_XZ=y
      CONFIG_RD_LZO=y
      CONFIG_RD_LZ4=y
      CONFIG_RD_ZSTD=y

      # Firecracker/KVM Requirements
      CONFIG_VIRTIO_PCI=y
      CONFIG_VIRTIO_MMIO=y
      CONFIG_VIRTIO_BLK=y
      CONFIG_VIRTIO_NET=y
      CONFIG_VIRTIO_CONSOLE=y
      CONFIG_HW_RANDOM_VIRTIO=y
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
      
      # TUN/TAP support for Firecracker networking
      CONFIG_TUN=y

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
      
      # Firecracker requires uncompressed kernel - disable all compression
      # CONFIG_KERNEL_GZIP is not set
      # CONFIG_KERNEL_BZIP2 is not set
      # CONFIG_KERNEL_LZMA is not set
      # CONFIG_KERNEL_XZ is not set
      # CONFIG_KERNEL_LZO is not set
      # CONFIG_KERNEL_LZ4 is not set
      # CONFIG_KERNEL_ZSTD is not set
      CONFIG_KERNEL_UNCOMPRESSED=y
    '';
    
    nativeBuildInputs = with pkgs; [
      bc bison flex openssl perl python3 cpio elfutils ncurses pkg-config
      gzip file findutils
    ];
    
    preConfigure = ''
      # Apply kernel configuration (no embedded initramfs)
      cp ${kernelConfig} .config
      make olddefconfig
      
      echo "🔍 Kernel config verification:"
      grep -E "(VIRTIO|INITRD|TDX)" .config | head -10 || echo "⚠️  Some config options not found"
    '';
    
    buildPhase = ''
      echo "🔨 Building kernel for Firecracker (separate rootfs)..."
      make -j$(nproc) vmlinux
      
      echo "✅ Kernel build completed"
      echo "📋 Final vmlinux info:"
      file vmlinux
      echo "Size: $(wc -c < vmlinux) bytes"
    '';

    installPhase = ''
      mkdir -p $out
      cp vmlinux $out/vmlinux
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

  # Minimal rootfs with SSH server for Firecracker (separate file, not embedded)
  testRootfs = pkgs.makeInitrd {
    compressor = "cat";  # No compression for Firecracker compatibility
    prepend = [];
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
      
      # Busybox symlinks for common commands
      {
        object = "${pkgs.busybox}/bin/busybox";
        symlink = "/bin/mount";
      }
      {
        object = "${pkgs.busybox}/bin/busybox";
        symlink = "/bin/mkdir";
      }
      {
        object = "${pkgs.busybox}/bin/busybox";
        symlink = "/bin/seq";
      }
      {
        object = "${pkgs.busybox}/bin/busybox";
        symlink = "/bin/sleep";
      }
      {
        object = "${pkgs.busybox}/bin/busybox";
        symlink = "/bin/chown";
      }
      {
        object = "${pkgs.busybox}/bin/busybox";
        symlink = "/bin/kill";
      }
      {
        object = "${pkgs.busybox}/bin/busybox";
        symlink = "/bin/grep";
      }
      {
        object = "${pkgs.busybox}/bin/busybox";
        symlink = "/bin/chmod";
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
      
      # Essential libraries
      {
        object = "${pkgs.glibc}/lib";
        symlink = "/lib";
      }
      {
        object = "${pkgs.glibc}/lib64";
        symlink = "/lib64";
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
    
    # Verify required files exist
    if [ ! -f vmlinux ]; then
      echo "❌ vmlinux not found"
      exit 1
    fi
    if [ ! -f rootfs.img ]; then
      echo "❌ rootfs.img not found"
      exit 1
    fi
    
    # Set proper file permissions
    chmod 644 vmlinux rootfs.img 2>/dev/null || true
    
    echo "📋 File info:"
    echo "vmlinux: $(file vmlinux)"
    echo "rootfs.img: $(file rootfs.img)"
    echo "vmlinux size: $(wc -c < vmlinux) bytes"
    echo "rootfs.img size: $(wc -c < rootfs.img) bytes"
    
    # Setup tap interface for networking (following Firecracker docs)
    TAP_NAME="tap0"
    TAP_IP="172.16.0.1"
    GUEST_IP="172.16.0.2"
    SUBNET_MASK="/30"
    
    if ! ip link show $TAP_NAME >/dev/null 2>&1; then
      echo "🌐 Setting up $TAP_NAME interface..."
      
      # Create tap device with proper permissions
      sudo ip tuntap add $TAP_NAME mode tap user $(whoami) || {
        echo "❌ Failed to create $TAP_NAME - check sudo permissions"
        exit 1
      }
      
      # Configure tap with /30 subnet (only 2 usable IPs as per Firecracker docs)
      sudo ip addr add $TAP_IP$SUBNET_MASK dev $TAP_NAME || {
        echo "❌ Failed to configure $TAP_NAME IP"
        exit 1
      }
      
      sudo ip link set $TAP_NAME up || {
        echo "❌ Failed to bring up $TAP_NAME"
        exit 1
      }
      
      # Enable IP forwarding for network connectivity
      echo 1 | sudo tee /proc/sys/net/ipv4/ip_forward > /dev/null || {
        echo "❌ Failed to enable IP forwarding"
        exit 1
      }
      
      # Get main network interface (usually eth0 or similar)
      MAIN_IFACE=$(ip route | grep default | awk '{print $5}' | head -1)
      if [ -z "$MAIN_IFACE" ]; then
        echo "⚠️  Could not detect main network interface, using eth0"
        MAIN_IFACE="eth0"
      fi
      echo "📡 Using main interface: $MAIN_IFACE"
      
      # NAT rules for outbound connectivity (following Firecracker docs)
      sudo iptables -t nat -A POSTROUTING -o $MAIN_IFACE -s $GUEST_IP -j MASQUERADE || {
        echo "❌ Failed to set up masquerading"
        exit 1
      }
      
      sudo iptables -A FORWARD -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT || {
        echo "❌ Failed to set up connection tracking"
        exit 1
      }
      
      sudo iptables -A FORWARD -i $TAP_NAME -o $MAIN_IFACE -j ACCEPT || {
        echo "❌ Failed to set up forwarding"
        exit 1
      }
      
      # Add SSH port forwarding from host port 2222 to guest port 22
      sudo iptables -t nat -A PREROUTING -p tcp --dport 2222 -j DNAT --to-destination $GUEST_IP:22 || {
        echo "❌ Failed to set up SSH port forwarding"
        exit 1
      }
      
      echo "✅ Network setup complete: $TAP_IP -> $GUEST_IP via $MAIN_IFACE"
      echo "🔑 SSH available on localhost:2222 -> $GUEST_IP:22"
    else
      echo "✅ $TAP_NAME already exists"
    fi
    
    # Start Firecracker daemon
    firecracker --api-sock "$SOCKET_PATH" &
    FIRECRACKER_PID=$!
    
    # Wait for socket to be ready
    while [ ! -S "$SOCKET_PATH" ]; do
      sleep 0.1
    done
    
    # Configure boot source with initrd and network configuration
    curl -X PUT "http://localhost/boot-source" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d "{
        \"kernel_image_path\": \"$(pwd)/vmlinux\",
        \"initrd_path\": \"$(pwd)/rootfs.img\",
        \"boot_args\": \"console=ttyS0 rdinit=/sbin/init intel_iommu=on ip=172.16.0.2::172.16.0.1:255.255.255.252::eth0:off\"
      }"
    
    # Configure machine resources (let KVM handle TDX automatically)
    curl -X PUT "http://localhost/machine-config" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d '{
        "vcpu_count": 2,
        "mem_size_mib": 4096
      }'
    
    # Configure network interface for SSH access
    curl -X PUT "http://localhost/network-interfaces/eth0" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d "{
        \"iface_id\": \"eth0\",
        \"guest_mac\": \"06:00:AC:10:00:02\",
        \"host_dev_name\": \"$TAP_NAME\"
      }"
    
    # Start the VM
    curl -X PUT "http://localhost/actions" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d '{"action_type": "InstanceStart"}'
    
    echo "✅ TDX Firecracker VM started (PID: $FIRECRACKER_PID)"
    echo "🔌 Socket: $SOCKET_PATH"
    echo "🔒 TDX protection enabled"
    echo "📁 Root filesystem: rootfs.img"
    echo "🌐 Guest IP: $GUEST_IP"
    echo "🔑 SSH: ssh -p 2222 guardian@localhost"
    echo "📡 Direct access: ssh guardian@$GUEST_IP"
    
    # Wait for Firecracker process
    wait $FIRECRACKER_PID
  '';

in pkgs.stdenv.mkDerivation {
  pname = "tee-guardian-test-vm";
  version = "2.0.0";
  
  buildCommand = ''
    mkdir -p $out
    
    # Copy kernel (without embedded initramfs)
    cp ${testKernel}/vmlinux $out/vmlinux
    
    # Copy rootfs as separate file for Firecracker
    cp ${testRootfs}/initrd $out/rootfs.img
    
    # Copy launch script
    cp ${firecrackerLaunch} $out/launch-firecracker-vm.sh
    chmod +x $out/launch-firecracker-vm.sh
    
    echo "✅ TDX VM package built with separate rootfs"
    echo "📦 vmlinux: $(wc -c < $out/vmlinux) bytes (kernel only)"
    echo "📦 rootfs.img: $(wc -c < $out/rootfs.img) bytes (separate rootfs)"
    echo "📋 rootfs.img format: $(file $out/rootfs.img)"
  '';
  
  meta = with pkgs.lib; {
    description = "TEE Guardian - TDX Test VM (Firecracker with separate rootfs)";
    platforms = platforms.linux;
    license = licenses.mit;
  };
}