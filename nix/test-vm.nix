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

  # Comprehensive debug script for VM troubleshooting
  debugScript = pkgs.writeScript "vm-debug" ''
    #!/bin/bash
    
    echo "🔍 TDX Test VM Debug Report"
    echo "=========================="
    echo "Timestamp: $(date)"
    echo "Hostname: $(hostname)"
    echo ""
    
    # System Information
    echo "📋 System Information:"
    echo "Kernel: $(uname -r)"
    echo "Architecture: $(uname -m)"
    echo "Uptime: $(cat /proc/uptime | cut -d' ' -f1) seconds"
    echo ""
    
    # Process Information
    echo "🔄 Process Information:"
    echo "Init PID 1: $(ps -p 1 -o comm= 2>/dev/null || echo 'unknown')"
    echo "Total processes: $(ps aux | wc -l)"
    echo "SSH daemon: $(ps aux | grep sshd | grep -v grep | wc -l) processes"
    echo ""
    
    # Memory and CPU
    echo "💾 Resources:"
    if [ -f /proc/meminfo ]; then
      TOTAL_MEM=$(grep MemTotal /proc/meminfo | awk '{print $2}')
      FREE_MEM=$(grep MemFree /proc/meminfo | awk '{print $2}')
      echo "Memory: $((FREE_MEM/1024))MB free / $((TOTAL_MEM/1024))MB total"
    fi
    echo "CPU cores: $(grep -c processor /proc/cpuinfo 2>/dev/null || echo 'unknown')"
    echo ""
    
    # Network Configuration
    echo "🌐 Network Configuration:"
    echo "Interfaces:"
    ip link show 2>/dev/null | grep -E '^[0-9]+:' | while read line; do
      echo "  $line"
    done
    echo ""
    
    echo "IP Addresses:"
    ip addr show 2>/dev/null | grep -E 'inet ' | while read line; do
      echo "  $line"
    done
    echo ""
    
    echo "Routes:"
    ip route show 2>/dev/null | while read line; do
      echo "  $line"
    done
    echo ""
    
    # Connectivity Tests
    echo "🔗 Connectivity Tests:"
    
    # Test loopback
    if ping -c 1 -W 1 127.0.0.1 >/dev/null 2>&1; then
      echo "✅ Loopback (127.0.0.1) - OK"
    else
      echo "❌ Loopback (127.0.0.1) - FAIL"
    fi
    
    # Test host gateway
    if ping -c 1 -W 2 172.16.0.1 >/dev/null 2>&1; then
      echo "✅ Host gateway (172.16.0.1) - OK"
    else
      echo "❌ Host gateway (172.16.0.1) - FAIL"
    fi
    
    # Test external connectivity
    if ping -c 1 -W 3 8.8.8.8 >/dev/null 2>&1; then
      echo "✅ External DNS (8.8.8.8) - OK"
    else
      echo "❌ External DNS (8.8.8.8) - FAIL"
    fi
    echo ""
    
    # SSH Service Status
    echo "🔑 SSH Service:"
    if netstat -tln 2>/dev/null | grep -q ":22 "; then
      echo "✅ SSH listening on port 22"
      echo "SSH connections:"
      netstat -tn 2>/dev/null | grep ":22 " | while read line; do
        echo "  $line"
      done
    else
      echo "❌ SSH not listening on port 22"
    fi
    echo ""
    
    # Filesystem Information
    echo "📁 Filesystem:"
    echo "Root filesystem:"
    df -h / 2>/dev/null | tail -1 || echo "  df command failed"
    echo ""
    echo "Mount points:"
    mount | while read line; do
      echo "  $line"
    done
    echo ""
    
    # TDX/Hardware Information
    echo "🔒 TDX/Hardware:"
    if [ -d /sys/firmware/tdx ]; then
      echo "✅ TDX firmware directory exists"
      ls -la /sys/firmware/tdx/ 2>/dev/null | while read line; do
        echo "  $line"
      done
    else
      echo "❌ TDX firmware directory not found"
    fi
    
    if [ -f /proc/cpuinfo ]; then
      echo "CPU features:"
      grep -E 'flags|features' /proc/cpuinfo | head -1 | cut -d: -f2 | tr ' ' '\n' | grep -E 'tdx|tme|sgx' | while read feature; do
        echo "  $feature"
      done
    fi
    echo ""
    
    # Recent kernel messages
    echo "📋 Recent Kernel Messages:"
    if [ -f /proc/kmsg ]; then
      echo "Kernel ring buffer available"
    else
      echo "No kernel ring buffer access"
    fi
    echo ""
    
    # Environment
    echo "🌍 Environment:"
    echo "PATH: $PATH"
    echo "USER: $USER"
    echo "HOME: $HOME"
    echo "PWD: $PWD"
    echo ""
    
    # Available commands
    echo "🛠️  Available Commands:"
    for cmd in bash sh busybox ip ping netstat ps mount cat grep ls wc date kill; do
      if which $cmd >/dev/null 2>&1; then
        echo "✅ $cmd: $(which $cmd)"
      else
        echo "❌ $cmd: not found"
      fi
    done
    echo ""
    
    # Cargo/Rust environment (if available)
    echo "🦀 Rust Environment:"
    if [ -d /workspace ]; then
      echo "Workspace directory: $(ls -la /workspace 2>/dev/null | wc -l) items"
      if [ -f /workspace/Cargo.toml ]; then
        echo "✅ Cargo.toml found"
      else
        echo "❌ Cargo.toml not found"
      fi
    else
      echo "❌ Workspace directory not found"
    fi
    
    if which cargo >/dev/null 2>&1; then
      echo "✅ Cargo available: $(cargo --version 2>/dev/null || echo 'version unknown')"
    else
      echo "❌ Cargo not available"
    fi
    echo ""
    
    echo "=========================="
    echo "🔍 Debug report complete"
  '';

  # Network test script for connectivity validation
  networkTestScript = pkgs.writeScript "network-test" ''
    #!/bin/bash
    
    echo "🌐 Network Connectivity Test"
    echo "============================"
    
    # Test sequence with detailed output
    tests=(
      "127.0.0.1:Loopback"
      "172.16.0.1:Host_Gateway" 
      "172.16.0.2:Self_IP"
      "8.8.8.8:External_DNS"
      "1.1.1.1:Cloudflare_DNS"
    )
    
    for test in "''${tests[@]}"; do
      ip=$(echo $test | cut -d: -f1)
      name=$(echo $test | cut -d: -f2)
      
      echo -n "Testing $name ($ip)... "
      
      if ping -c 1 -W 2 $ip >/dev/null 2>&1; then
        # Get timing info
        time=$(ping -c 1 -W 2 $ip 2>/dev/null | grep 'time=' | sed 's/.*time=\([0-9.]*\).*/\1/')
        echo "✅ OK (''${time}ms)"
      else
        echo "❌ FAIL"
      fi
    done
    
    echo ""
    echo "🔍 Network Interface Details:"
    ip addr show | grep -E '^[0-9]+:|inet '
    
    echo ""
    echo "🛣️  Routing Table:"
    ip route show
    
    echo ""
    echo "🔌 Active Connections:"
    netstat -tuln 2>/dev/null | head -10
  '';

  # Bash init script with streaming logs - no Python dependencies
  vmInit = pkgs.writeScript "vm-init" ''
    #!/bin/bash
    set -e
    
    # Stream all output to console with timestamps
    exec > >(while IFS= read -r line; do echo "[$(date '+%H:%M:%S')] $line"; done) 2>&1
    
    log() {
      echo "[$1] $2"
    }
    
    log "INIT" "🚀 Starting TDX Test VM..."
    
    # Mount essential filesystems
    log "MOUNT" "Mounting essential filesystems..."
    mount -t proc proc /proc
    mount -t sysfs sysfs /sys
    mount -t devtmpfs devtmpfs /dev
    mount -t tmpfs tmpfs /tmp
    mkdir -p /run
    mount -t tmpfs tmpfs /run
    log "MOUNT" "✅ Filesystems mounted"
    
    # Setup networking (simple static config)
    log "NET" "Configuring network..."
    ip link set lo up
    log "NET" "Loopback up"
    
    ip addr add 172.16.0.2/30 dev eth0
    ip link set eth0 up
    log "NET" "eth0 configured: 172.16.0.2/30"
    
    ip route add default via 172.16.0.1
    log "NET" "Default route: 172.16.0.1"
    
    # Test connectivity
    if ping -c 1 -W 2 172.16.0.1 >/dev/null 2>&1; then
      log "NET" "✅ Host connectivity OK"
    else
      log "NET" "⚠️  Host ping failed (may be normal)"
    fi
    
    # Setup users and directories
    log "SETUP" "Creating directories..."
    mkdir -p /home/guardian /workspace /var/log /run/sshd
    chown 1000:1000 /home/guardian /workspace
    log "SETUP" "✅ Directories created"
    
    # Start SSH daemon
    log "SSH" "Starting SSH daemon..."
    /usr/sbin/sshd -f /etc/ssh/sshd_config -D &
    SSH_PID=$!
    
    # Wait for SSH to be ready
    for i in {1..10}; do
      if netstat -tln 2>/dev/null | grep -q ":22 "; then
        log "SSH" "✅ SSH daemon ready (PID: $SSH_PID)"
        break
      fi
      if [ $i -eq 10 ]; then
        log "SSH" "❌ SSH daemon failed to start"
        exit 1
      fi
      sleep 1
    done
    
    log "READY" "✅ TDX Test VM ready"
    log "READY" "🌐 IP: 172.16.0.2"
    log "READY" "🔑 SSH: guardian@172.16.0.2"
    log "READY" "📁 Workspace: /workspace"
    
    # Keep running and log periodic status
    while true; do
      sleep 30
      log "STATUS" "VM running - SSH PID: $SSH_PID"
      
      # Check if SSH is still running
      if ! kill -0 $SSH_PID 2>/dev/null; then
        log "ERROR" "SSH daemon died, restarting..."
        /usr/sbin/sshd -f /etc/ssh/sshd_config -D &
        SSH_PID=$!
      fi
    done
  '';

  # Use stable kernel with TDX support
  testKernel = pkgs.linux_6_6.override {
    structuredExtraConfig = with pkgs.lib.kernel; {
      # TDX Guest Support
      INTEL_TDX_GUEST = yes;
      TDX_GUEST_DRIVER = yes;
      CC_PLATFORM = yes;
      CONFIDENTIAL_COMPUTING = yes;
      
      # Firecracker Requirements - MMIO-based virtio (NOT PCI)
      VIRTIO = yes;                     # Core virtio support
      VIRTIO_MMIO = yes;               # Memory-mapped I/O transport (CRITICAL for Firecracker)
      VIRTIO_NET = yes;                # Virtio network device support
      VIRTIO_BLK = yes;                # Block device support
      VIRTIO_CONSOLE = yes;            # Console support
      VIRTIO_VSOCKETS = yes;           # Vsock socket support
      VIRTIO_BALLOON = yes;            # Memory balloon support
      KVM_GUEST = yes;                 # KVM guest support
      PARAVIRT = yes;                  # Paravirtualization support
      
      # Networking - Essential for TAP/NAT
      TUN = yes;                       # TUN/TAP device support (required)
      NET = yes;                       # Networking support
      INET = yes;                      # TCP/IP networking
      PACKET = yes;                    # Packet socket
      BRIDGE = yes;                    # 802.1d Ethernet Bridging
      NETFILTER = yes;                 # Core netfilter support
      NF_CONNTRACK = yes;              # Connection tracking support
      NF_NAT = yes;                    # Network Address Translation
      IP_NF_IPTABLES = yes;            # IP tables support
      IP_NF_FILTER = yes;              # IP packet filtering
      IP_NF_NAT = yes;                 # iptables NAT support
      
      # Network namespaces (required for jailer)
      NET_NS = yes;                    # Network namespace support
      UTS_NS = yes;                    # UTS namespace support
      IPC_NS = yes;                    # IPC namespace support
      USER_NS = yes;                   # User namespace support
      PID_NS = yes;                    # PID namespace support
      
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
      
      # Performance optimization
      PREEMPT_VOLUNTARY = yes;         # Better network throughput
      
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

  # Minimal rootfs - pure bash/busybox, no Python
  testRootfs = pkgs.makeInitrd {
    compressor = "gzip";
    contents = [
      # Init system (bash-based)
      { object = vmInit; symlink = "/sbin/init"; }
      
      # Core shells and utilities
      { object = "${pkgs.bash}/bin/bash"; symlink = "/bin/bash"; }
      { object = "${pkgs.bash}/bin/bash"; symlink = "/bin/sh"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/busybox"; }
      
      # Essential busybox commands
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/mount"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/mkdir"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/sleep"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/chown"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/ping"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/netstat"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/date"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/kill"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/ps"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/grep"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/cat"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/echo"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/ls"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/wc"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/df"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/hostname"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/uname"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/head"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/tail"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/cut"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/sed"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/awk"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/which"; }
      { object = "${pkgs.busybox}/bin/busybox"; symlink = "/bin/tr"; }
      
      # Networking tools
      { object = "${pkgs.iproute2}/bin/ip"; symlink = "/bin/ip"; }
      
      # SSH server (minimal setup)
      { object = "${pkgs.openssh}/bin/sshd"; symlink = "/usr/sbin/sshd"; }
      { object = sshdConfig; symlink = "/etc/ssh/sshd_config"; }
      { object = sshHostKeys; symlink = "/"; }
      
      # User and system configuration
      { object = passwdFile; symlink = "/etc/passwd"; }
      { object = groupFile; symlink = "/etc/group"; }
      { object = guardianHomeDir; symlink = "/"; }
      { object = workspaceDir; symlink = "/"; }
      
      # Debug and test scripts
      { object = debugScript; symlink = "/usr/bin/vm-debug"; }
      { object = networkTestScript; symlink = "/usr/bin/network-test"; }
      
      # Essential libraries (minimal)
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
         \"boot_args\": \"console=ttyS0 reboot=k panic=1 pci=off rdinit=/sbin/init\"      }" || exit 1
    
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