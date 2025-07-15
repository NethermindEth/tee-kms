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

  # Simplified init script - no network auto-configuration conflicts
  vmInit = pkgs.writeScript "vm-init" ''
    #!/bin/sh
    set -e
    exec > /dev/console 2>&1
    
    echo "🚀 Starting TDX Test VM..."
    
    # Mount essential filesystems
    mount -t proc proc /proc
    mount -t sysfs sysfs /sys
    mount -t devtmpfs devtmpfs /dev
    mount -t tmpfs tmpfs /tmp
    mkdir -p /run
    mount -t tmpfs tmpfs /run
    
    # Setup networking (simple static config - no conflicts with guardian)
    ip link set lo up
    ip addr add 172.16.0.2/30 dev eth0
    ip link set eth0 up
    ip route add default via 172.16.0.1
    
    # Setup users and directories
    mkdir -p /home/guardian /workspace /var/log /run/sshd
    chown 1000:1000 /home/guardian /workspace
    
    # Start SSH daemon
    /usr/sbin/sshd -f /etc/ssh/sshd_config -D &
    
    echo "✅ TDX Test VM ready"
    echo "🌐 IP: 172.16.0.2"
    echo "🔑 SSH: guardian@172.16.0.2"
    
    # Keep running
    while true; do sleep 30; done
  '';

  # Use stable kernel with TDX support
  testKernel = pkgs.linux_6_6.override {
    structuredExtraConfig = with pkgs.lib.kernel; {
      # TDX Guest Support
      INTEL_TDX_GUEST = yes;
      TDX_GUEST_DRIVER = yes;
      CC_PLATFORM = yes;
      CONFIDENTIAL_COMPUTING = yes;
      
      # Firecracker Requirements
      VIRTIO_PCI = yes;
      VIRTIO_NET = yes;
      VIRTIO_BLK = yes;
      VIRTIO_CONSOLE = yes;
      KVM_GUEST = yes;
      PARAVIRT = yes;
      
      # Networking
      TUN = yes;
      NET = yes;
      INET = yes;
      PACKET = yes;
      
      # Essential filesystems
      PROC_FS = yes;
      SYSFS = yes;
      DEVTMPFS = yes;
      TMPFS = yes;
      
      # Initramfs support
      BLK_DEV_INITRD = yes;
      RD_GZIP = yes;
      
      # Console support
      SERIAL_8250 = yes;
      SERIAL_8250_CONSOLE = yes;
      
      # Security
      SECURITY = yes;
      SECCOMP = yes;
    };
  };

  # SSH host keys generation
  sshHostKeys = pkgs.runCommand "ssh-host-keys" {} ''
    mkdir -p $out/etc/ssh
    ${pkgs.openssh}/bin/ssh-keygen -t rsa -f $out/etc/ssh/ssh_host_rsa_key -N "" -q
    ${pkgs.openssh}/bin/ssh-keygen -t ed25519 -f $out/etc/ssh/ssh_host_ed25519_key -N "" -q
    chmod 600 $out/etc/ssh/ssh_host_*_key
    chmod 644 $out/etc/ssh/ssh_host_*.pub
  '';

  # Minimal rootfs with essential components only
  testRootfs = pkgs.makeInitrd {
    compressor = "gzip";  # Standard compression
    contents = [
      # Init system
      { object = vmInit; symlink = "/sbin/init"; }
      
      # Essential binaries
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/busybox"; }
      { object = "${pkgs.bash}/bin/bash"; symlink = "/bin/bash"; }
      { object = "${pkgs.bash}/bin/bash"; symlink = "/bin/sh"; }
      
      # Busybox symlinks for essential commands
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/mount"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/mkdir"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/sleep"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/chown"; }
      
      # Networking
      { object = "${pkgs.iproute2}/bin/ip"; symlink = "/bin/ip"; }
      
      # SSH server
      { object = "${pkgs.openssh}/bin/sshd"; symlink = "/usr/sbin/sshd"; }
      { object = sshdConfig; symlink = "/etc/ssh/sshd_config"; }
      { object = sshHostKeys; symlink = "/"; }
      
      # User configuration
      { object = passwdFile; symlink = "/etc/passwd"; }
      { object = groupFile; symlink = "/etc/group"; }
      { object = guardianHomeDir; symlink = "/"; }
      { object = workspaceDir; symlink = "/"; }
      
      # Essential libraries
      { object = "${pkgs.glibc}/lib"; symlink = "/lib"; }
      { object = "${pkgs.glibc}/lib64"; symlink = "/lib64"; }
    ];
  };

  # Simplified Firecracker launch script - no network setup (handled by guardian)
  firecrackerLaunch = pkgs.writeScript "launch-firecracker-vm.sh" ''
    #!/bin/bash
    set -e
    
    SOCKET_PATH="/tmp/firecracker-$$.socket"
    
    cleanup() {
      rm -f "$SOCKET_PATH"
    }
    trap cleanup EXIT
    
    echo "🔥 Starting Firecracker VM..."
    
    # Verify files exist
    if [ ! -f vmlinux ] || [ ! -f rootfs.img ]; then
      echo "❌ Required files missing"
      exit 1
    fi
    
    # Start Firecracker (no network setup - handled by guardian)
    firecracker --api-sock "$SOCKET_PATH" &
    FIRECRACKER_PID=$!
    
    # Wait for socket
    while [ ! -S "$SOCKET_PATH" ]; do
      sleep 0.1
    done
    
    # Configure boot source (minimal boot args)
    curl -X PUT "http://localhost/boot-source" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d "{
        \"kernel_image_path\": \"$(pwd)/vmlinux\",
        \"initrd_path\": \"$(pwd)/rootfs.img\",
        \"boot_args\": \"console=ttyS0 rdinit=/sbin/init\"
      }" || exit 1
    
    # Configure machine
    curl -X PUT "http://localhost/machine-config" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d '{
        "vcpu_count": 2,
        "mem_size_mib": 2048
      }' || exit 1
    
    # Configure network (use existing TAP interface)
    curl -X PUT "http://localhost/network-interfaces/eth0" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d '{
        "iface_id": "eth0",
        "guest_mac": "06:00:AC:10:00:02",
        "host_dev_name": "tap0"
      }' || exit 1
    
    # Start VM
    curl -X PUT "http://localhost/actions" \
      --unix-socket "$SOCKET_PATH" \
      -H "Content-Type: application/json" \
      -d '{"action_type": "InstanceStart"}' || exit 1
    
    echo "✅ Firecracker VM started (PID: $FIRECRACKER_PID)"
    echo "🌐 Guest IP: 172.16.0.2"
    echo "🔑 SSH: guardian@172.16.0.2"
    
    # Wait for Firecracker
    wait $FIRECRACKER_PID
  '';

in pkgs.stdenv.mkDerivation {
  pname = "tee-guardian-test-vm";
  version = "2.0.0";
  
  buildCommand = ''
    mkdir -p $out
    
    # Copy kernel
    cp ${testKernel}/vmlinux $out/vmlinux
    
    # Copy rootfs
    cp ${testRootfs}/initrd $out/rootfs.img
    
    # Copy launch script
    cp ${firecrackerLaunch} $out/launch-firecracker-vm.sh
    chmod +x $out/launch-firecracker-vm.sh
    
    echo "✅ Simplified TDX VM package built"
    echo "📦 vmlinux: $(wc -c < $out/vmlinux) bytes"
    echo "📦 rootfs.img: $(wc -c < $out/rootfs.img) bytes"
  '';
  
  meta = with pkgs.lib; {
    description = "TEE Guardian - Simplified TDX Test VM";
    platforms = platforms.linux;
    license = licenses.mit;
  };
}