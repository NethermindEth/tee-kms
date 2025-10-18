{ config, pkgs, lib, qemu-tdx, ... }:

{
  imports = [
    ./common.nix
  ];

  config.disko.devices = {
    disk = {
      nvme0 = {
        type = "disk";
        device = "/dev/disk/by-id/${config.host.bootDrives.primary.id}";
        content = {
          type = "gpt";
          partitions = {
            ESP = {
              size = "512M";
              type = "EF00";
              content = {
                type = "filesystem";
                format = "vfat";
                mountpoint = "/boot";
                mountOptions = [ "umask=0077" ];
              };
            };
            root = {
              size = "100%";
              content = {
                type = "mdraid";
                name = "root_raid";
              };
            };
          };
        };
      };
      nvme1 = {
        type = "disk";
        device = "/dev/disk/by-id/${config.host.bootDrives.mirror.id}";
        content = {
          type = "gpt";
          partitions = {
            ESP_backup = {
              size = "512M";
              type = "EF00";
              content = {
                type = "filesystem";
                format = "vfat";
              };
            };
            root = {
              size = "100%";
              content = {
                type = "mdraid";
                name = "root_raid";
              };
            };
          };
        };
      };
    };
    mdadm = {
      root_raid = {
        type = "mdadm";
        level = 1;
        content = {
          type = "filesystem";
          format = "ext4";
          mountpoint = "/";
          mountOptions = [ "defaults" "noatime" ];
        };
      };
    };
  };

  config.boot.extraModprobeConfig = lib.mkIf (config.host.passthroughDrives != []) ''
    # VFIO-PCI passthrough for ${toString (builtins.length config.host.passthroughDrives)} external NVMe drives
    ${lib.concatMapStringsSep "\n" (drive: 
      "# ${drive.id} at ${drive.pciAddress}"
    ) config.host.passthroughDrives}
    
    options vfio-pci ids=144d:a80a
  '';



  config.boot.kernelPackages = let
      linux_tdx_pkg = { fetchurl, buildLinux, ... } @ args:

        buildLinux (args // rec {
          version = "6.16.8";
          modDirVersion = version;


          src = pkgs.fetchurl {
            url = "mirror://kernel/linux/kernel/v6.x/linux-${version}.tar.xz";
            sha256 = "sha256-IxMRvXCE3DEplE0mu0O+b/g32oL7IQSmdwSuvKi/pp8=";
          };

          # defconfig = "x86_64_defconfig";
          # enableCommonConfig = false;
          # features = { };

          structuredExtraConfig = with lib.kernel; {
            # Disable KEXEC and dependent options (that are set in common-config.nix)
            KEXEC = lib.mkForce no;
            KEXEC_FILE = lib.mkForce unset;
            KEXEC_JUMP = lib.mkForce unset;
            CRASH_DUMP = lib.mkForce unset;
            PROC_VMCORE = lib.mkForce unset;

            # INTEL_TDX_HOST & CONTIG_ALLOC dependencies
            CPU_SUP_INTEL = yes;
            X86_X2APIC = yes;
            X86_MCE = yes;
            KVM = yes;
            KVM_INTEL = yes;
            MEMORY_ISOLATION = yes;
            CMA = yes;
            COMPACTION = yes;

            # TDX Host support
            INTEL_TDX_HOST = yes;

            # Disable Other common-config.nix artifacts
            CRC32_SELFTEST = lib.mkForce unset;
            CRYPTO_TEST = lib.mkForce unset;
            POWER_RESET_GPIO = lib.mkForce unset;
            POWER_RESET_GPIO_RESTART = lib.mkForce unset;
            REISERFS_FS_POSIX_ACL = lib.mkForce unset;
            REISERFS_FS_SECURITY = lib.mkForce unset;
            REISERFS_FS_XATTR = lib.mkForce unset;
          };
        });

      linux_tdx = pkgs.callPackage linux_tdx_pkg {};
    in 
       pkgs.recurseIntoAttrs (pkgs.linuxPackagesFor linux_tdx);

  config.boot.kernelParams = [
      # === TDX CORE REQUIREMENTS ===
      "kvm_intel.tdx=1"           # Enable TDX in KVM
      "intel_iommu=on"            # Enable IOMMU - required for TDX
      "iommu=pt"                  # IOMMU passthrough mode for performance
      "nohibernate"               # Disable hibernation - prevents TDX state leakage
      
      # === MEMORY SECURITY (Critical for TDX Memory Isolation) ===
      "slab_nomerge"              # Don't merge slabs - prevents heap exploitation
      "page_poison=1"             # Poison freed pages - essential for TDX memory isolation
      "page_alloc.shuffle=1"      # Randomize page allocation - prevents predictable memory layout
      "slub_debug=FZP"            # SLUB debugging for memory safety
      
      # === HYPERVISOR PERFORMANCE OPTIMIZATIONS ===
      "processor.max_cstate=1"    # Disable deep sleep states for consistent VM performance
      "intel_idle.max_cstate=0"   # Keep CPU awake for immediate VM responsiveness
      "idle=poll"                 # Polling instead of halts for minimal latency
      "tsc=reliable"              # Use TSC as reliable clocksource
      "clocksource=tsc"           # Fastest clock source for VMs
      "nohz=off"                  # Disable tickless operation for predictable timing
      "rcu_nocbs=0-15"            # RCU callback offloading (adjust based on CPU count)
      "isolcpus=2-15"             # Isolate CPUs for VM workloads (adjust based on CPU count)  
      "nohz_full=2-15"            # Full tickless for isolated VM CPUs
      "rcu_nocb_poll"             # Poll RCU callbacks for better performance
      
      # === SECURITY HARDENING ===
      # "panic=1"                   # Auto-reboot on panic - no manual intervention
      # "oops=panic"                # Treat oops as panic for immediate recovery
      # "mce=0"                     # Disable machine check exceptions handling by kernel
      # "pti=on"                    # Page Table Isolation (defense in depth)
      "spec_store_bypass_disable=on" # Speculative Store Bypass mitigation
      "l1tf=flush,nosmt"          # L1TF mitigation with SMT control
      
      # === ATTACK SURFACE REDUCTION ===
      "vga=0x317"                 # Headless VGA mode
      "nomodeset"                 # Disable kernel mode setting
      "console=ttyS0,115200"      # Serial console only for headless operation
      # "quiet"                     # Minimal boot messages
      # "loglevel=3"                # Reduce kernel log verbosity
      # "rd.systemd.show_status=false" # Hide systemd status during boot
      # "rd.udev.log_priority=3"    # Reduce udev logging
      # "plymouth.enable=0"         # Disable boot splash
      
      # === MEMORY MANAGEMENT FOR HYPERVISOR ===
      "cgroup_disable=memory"     # Disable memory cgroup (not needed for hypervisor-only)
      "nosoftlockup"              # Disable soft lockup detection for VM workloads
      "nmi_watchdog=0"            # Disable NMI watchdog for better performance
      
      # === NETWORK SECURITY ===
      "ipv6.disable=1"            # Disable IPv6 to reduce attack surface
    ];

  config.boot.blacklistedKernelModules = [
      # === VIRTUALIZATION GUEST DRIVERS (We're the TDX host, not guest) ===
      "virtio_balloon"        # Guest memory management (we're the host)
      "virtio_console"        # Guest console (we're the host)  
      "virtio_rng"            # Guest RNG (we're the host)
      
      # === HYPERVISOR-SPECIFIC GUEST MODULES (Prevent loading) ===
      "vmw_balloon"           # VMware guest balloon
      "vmw_vmci"              # VMware guest communication
      "hv_balloon"            # Hyper-V guest balloon
      "hv_utils"              # Hyper-V guest utilities
      "xen_balloon"           # Xen guest balloon
      "xen_evtchn"            # Xen guest event channels
      
      # === LEGACY HARDWARE (Prevent unexpected loading) ===
      "floppy"                # Floppy disk driver (legacy)
      "pcspkr"                # PC speaker (noisy, not needed)
      
      # === POWER MANAGEMENT (Always-on server optimization) ===
      "intel_powerclamp"      # Power clamping (interferes with VMs)
      "processor_thermal"     # Thermal throttling (let hardware handle)
      
      # === DEBUG MODULES (Security - prevent accidental loading) ===
      "kgdboc"                # Kernel debugger over console
      "kgdb"                  # Kernel debugger
      "kdb"                   # Kernel debugger
    ];

  # === VM TESTING VARIANT ===
  # Override configuration for local VM testing while preserving production config
  config.virtualisation.vmVariant = {
    assertions = lib.mkForce [];
    
    # Disable disko for VM testing - use simple filesystems instead
    virtualisation.fileSystems = lib.mkForce {
      "/" = {
        device = "/dev/disk/by-label/nixos";
        fsType = "ext4";
      };
    };
    
    # Override disko configuration for VM
    disko.devices = lib.mkForce {};
    
    # Enable simple filesystem setup for VM
    virtualisation.useDefaultFilesystems = true;
    virtualisation.diskSize = 4096;  # 4GB disk for testing
    
    # Enable serial console for VM testing
    systemd.services."serial-getty@ttyS0".enable = lib.mkForce true;
  };

  config.documentation.enable = false;
  config.environment.defaultPackages = [];
  config.environment.stub-ld.enable = false;
  
  config.programs = {
    less.lessopen = null;
    command-not-found.enable = false;
    fish.generateCompletions = false;
    nano.enable = false;
  };

  config.boot.enableContainers = false;

  config.xdg = {
    autostart.enable = false;
    icons.enable = false;
    mime.enable = false;
    sounds.enable = false;
  };


  # === SSH CONFIGURATION (PRODUCTION SECURITY) ===
  # Override common.nix to disable TCP forwarding for security
  config.services.openssh.settings.AllowTcpForwarding = false;

  # === SYSTEM CONFIGURATION ===
  config.system.stateVersion = "25.05";
  
  # Disable NSS modules since we disabled nscd (prevents assertion failure)
  config.system.nssModules = lib.mkForce [];
  
  # === MINIMAL NETWORKING (SSH ACCESS ONLY) ===
  config.networking = {
    networkmanager.enable = false;    # Use systemd-networkd instead for minimal overhead
    useNetworkd = true;               # Lighter than NetworkManager
    
    # Disable IPv6 to reduce attack surface  
    enableIPv6 = false;
    
    # Disable wireless (not needed for server)
    wireless.enable = false;
    
    # Firewall - SSH only
    firewall = {
      enable = true;
      allowedTCPPorts = [ 22 ];       # SSH only
      allowedUDPPorts = [ ];          # No UDP services
      
      # Additional hardening
      allowPing = false;              # Disable ping responses
      logReversePathDrops = true;     # Log suspicious packets
      
      # Block everything else
      extraCommands = ''
        # Drop all other incoming connections
        iptables -A INPUT -j DROP
        iptables -A FORWARD -j DROP
      '';
    };
    
    # Disable unnecessary network services
    networkmanager.dns = "none";
    resolvconf.enable = false;
  };

  # Time zone and internationalization
  config.time.timeZone = "UTC";
  config.i18n.defaultLocale = "en_US.UTF-8";

  config.environment.systemPackages = with pkgs; [
    qemu-tdx                        # TDX-enabled QEMU
    neovim                          # Text editor for configuration
    btop                            # System monitoring
    tmux                            # Terminal multiplexing for SSH sessions
    
    # === TDX HARDWARE DEBUGGING TOOLS ===
    msr-tools                       # MSR access for TDX debugging
    dmidecode                       # Hardware information
    
    iproute2                        # ip command for network management
  ];

  # === VIRTUALIZATION (TDX-OPTIMIZED LIBVIRT) ===
  config.virtualisation = {
    libvirtd = {
      enable = true;
      
      qemu = {
        package = qemu-tdx;             # Use TDX-enabled QEMU package
        ovmf.enable = false;            # We are manually building/managing firmware
        
        runAsRoot = true;
        swtpm.enable = false;           # No TPM emulation needed for TDX
      };
      
      # Libvirt daemon settings
      onBoot = "ignore";                # Don't auto-start VMs on boot
      onShutdown = "shutdown";          # Graceful shutdown of VMs
    };
    
    # Disable other virtualization
    docker.enable = false;
    podman.enable = false;
    containers.enable = false;
  };
  
  # === DISABLE QEMU BRIDGE HELPER (NOT NEEDED FOR USER NETWORKING) ===
  # Override the security wrapper to prevent the build error
  config.security.wrappers = lib.mkForce {};

  # === ULTRA-SECURE RUNTIME CONTROLS ===
  config.security = {
    sudo.enable = false;   # root-only system, no privilege escalation needed
    
    # CRITICAL: Lock kernel modules after boot  
    lockKernelModules = true;           # Prevents runtime module loading - critical for TDX integrity
    
    # CRITICAL: Protect kernel image from modification
    protectKernelImage = true;          # Prevents kernel modification - essential for TDX host security
    
    # CPU security features optimized for TDX
    allowSimultaneousMultithreading = true;    # TDX provides hardware isolation
    forcePageTableIsolation = false;          # Not needed with TDX hardware protection
    
    # L1 cache security (defense in depth)
    virtualisation.flushL1DataCache = "always"; # Always flush for maximum security
    
    apparmor.enable = false;            # No user processes to confine
    rtkit.enable = false;               # No real-time audio needed
    audit.enable = false;               # Disable audit system (minimal logging for performance)
    
    # Disable ACPI features that could be attack vectors
    acme.acceptTerms = false;           # No ACME certificates needed
  };

  config.boot.kernel.sysctl = {
    # === KERNEL SECURITY (MAXIMUM HARDENING) ===
    # "kernel.kptr_restrict" = 2;                  # Hide kernel pointers completely
    # "kernel.dmesg_restrict" = 1;                 # Restrict dmesg access
    # "kernel.printk" = "3 3 3 3";               # Reduce kernel log verbosity
    # "kernel.panic_on_oops" = 1;                 # Panic on kernel oops
    # "kernel.panic" = 10;                        # Reboot 10 seconds after panic
    # "kernel.sysrq" = 0;                         # Disable SysRq completely
    # "kernel.unprivileged_bpf_disabled" = 1;     # Disable unprivileged BPF
    "kernel.kexec_load_disabled" = 1;           # Disable kexec (conflicts with TDX)
    # "kernel.yama.ptrace_scope" = 3;             # Disable PTRACE completely
    # "kernel.perf_event_paranoid" = 3;           # Disable performance events
    # "kernel.modules_disabled" = 1;              # Lock kernel modules (set at runtime)
    
    # === MEMORY HARDENING ===
    "vm.mmap_rnd_bits" = 32;                    # Maximum ASLR entropy
    "vm.mmap_rnd_compat_bits" = 16;             # ASLR for 32-bit processes
    "vm.unprivileged_userfaultfd" = 0;          # Disable userfaultfd
    "vm.mmap_min_addr" = 65536;                 # Prevent NULL pointer dereference
    
    # === HYPERVISOR MEMORY PERFORMANCE ===
    "vm.dirty_ratio" = 15;                      # Dirty page ratio for VM I/O
    "vm.dirty_background_ratio" = 5;            # Background writeback threshold
    "vm.vfs_cache_pressure" = 50;               # Keep more VFS cache for VMs
    "vm.zone_reclaim_mode" = 1;                 # Enable zone reclaim for NUMA
    "vm.min_free_kbytes" = 131072;              # Reserve 128MB for VM allocations
    
    # === NETWORK SECURITY (IPv4 ONLY) ===
    "net.ipv4.conf.all.rp_filter" = 1;         # Strict reverse path filtering
    "net.ipv4.conf.default.rp_filter" = 1;
    "net.ipv4.conf.all.accept_redirects" = 0;   # No ICMP redirects
    "net.ipv4.conf.default.accept_redirects" = 0;
    "net.ipv4.conf.all.send_redirects" = 0;     # Don't send ICMP redirects
    "net.ipv4.conf.default.send_redirects" = 0;
    "net.ipv4.conf.all.accept_source_route" = 0; # No source routing
    "net.ipv4.conf.default.accept_source_route" = 0;
    "net.ipv4.conf.all.log_martians" = 1;      # Log suspicious packets
    "net.ipv4.conf.default.log_martians" = 1;
    "net.ipv4.icmp_echo_ignore_broadcasts" = 1; # Ignore broadcast pings
    "net.ipv4.icmp_ignore_bogus_error_responses" = 1; # Ignore bogus ICMP
    "net.ipv4.tcp_syncookies" = 1;              # SYN flood protection
    "net.ipv4.tcp_rfc1337" = 1;                 # TCP time-wait assassination protection
    
    # === DISABLE IPv6 (ATTACK SURFACE REDUCTION) ===
    "net.ipv6.conf.all.disable_ipv6" = 1;      # Disable IPv6 completely
    
    # === NETWORK PERFORMANCE FOR VMs ===
    "net.core.rmem_max" = 134217728;            # 128MB receive buffer
    "net.core.wmem_max" = 134217728;            # 128MB send buffer
    "net.core.rmem_default" = 262144;           # Default receive buffer
    "net.core.wmem_default" = 262144;           # Default send buffer
    "net.ipv4.tcp_rmem" = "4096 87380 134217728"; # TCP receive buffer sizes
    "net.ipv4.tcp_wmem" = "4096 65536 134217728"; # TCP send buffer sizes
    "net.core.netdev_max_backlog" = 5000;      # Network device backlog
    "net.ipv4.tcp_congestion_control" = "bbr"; # BBR congestion control
    
    # === FILE SYSTEM PERFORMANCE ===
    "fs.file-max" = 2097152;                   # Maximum file handles for VMs
    "fs.nr_open" = 1048576;                    # Maximum open files per process
    "fs.aio-max-nr" = 1048576;                 # Maximum AIO requests
    
    # === DISABLE CORE DUMPS (SECURITY) ===
    "fs.suid_dumpable" = 0;                    # No core dumps for suid processes
    "kernel.core_pattern" = "|/bin/false";     # Disable core dumps completely
    
    # === DISABLE BPF JIT (SECURITY) ===  
    "net.core.bpf_jit_enable" = 0;             # Disable BPF JIT compiler
    "net.core.bpf_jit_kallsyms" = 0;           # No BPF JIT symbols
  };

  config.hardware = {
    enableRedistributableFirmware = false;     # Only essential firmware (security)
    cpu.intel.updateMicrocode = true;          # Security updates for Intel TDX CPUs
  };

  config.nix = {
    settings = {
      experimental-features = [ "nix-command" "flakes" ];
      auto-optimise-store = false;               # Disable for performance (manual optimization)
      
      substituters = [
        "https://cache.nixos.org/"               # Official cache only
      ];
      trusted-public-keys = [
        "cache.nixos.org-1:6NCHdD59X431o0gWypbMrAURkbJ16ZPMQFGspcDShjY="
      ];
      
      sandbox = true;                            # Sandbox all builds
      restrict-eval = true;                      # Restrict eval for security
      allowed-users = [ "root" ];               # Only root can use nix
      trusted-users = [ "root" ];               # Only root is trusted
    };
  }; 
}
