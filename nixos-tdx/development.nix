{ config, pkgs, lib, qemu-tdx, tdx-qgs, ... }:

{
  imports = [
    ./common.nix
    ./modules/tdx-attestation.nix
    ./modules/mpa-registration.nix
    ./modules/sgx-dcap-pccs.nix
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

  config.boot.kernelPackages = let
    linux_tdx_pkg = { fetchurl, buildLinux, ... } @ args:

      buildLinux (args // rec {
        version = "6.17.7";
        modDirVersion = version;

        src = pkgs.fetchurl {
          url = "mirror://kernel/linux/kernel/v6.x/linux-${version}.tar.xz";
          sha256 = "sha256-3fLqDUQ54dVxNr42IxAq+UWPYB9bHLd+gyRuiK6gnQ4=";
        };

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

          # VFIO Device Passthrough
          VFIO_DEVICE_CDEV = yes;

          # The default nixpkgs kernel has the following options enabled by default:
          #   CONFIG_X86_SGX=y       # TDX guest support
          #   CONFIG_X86_SGX_KVM=y   # TDX KVM support
          #
          # This is the additional config ontop of x86_64_defconfig that is added to nixpkgs latest kernel:
          # nixpkgs/pkgs/os-specific/linux/kernel/common-config.nix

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
    "kvm_intel.tdx=1"
    "loglevel=7"
    "nohibernate"
    "iommu=pt"         # Passthrough mode for NVMe device passthrough
    "intel_iommu=on"
  ];

  config.powerManagement.cpuFreqGovernor = "performance";

  config.hardware.cpu.intel.sgx = {
    provision = {
      enable = true;
      mode = "0660";
      group = "sgx_prv";
    };
    enableDcapCompat = true;  # Create /dev/sgx/* symlinks
  };

  # Create SGX provisioning group
  config.users.groups.sgx_prv = {};

  config.environment.systemPackages = with pkgs; [
    qemu-tdx
    sgx-pck-id-retrieval-tool
    msr-tools
    dmidecode
    pciutils
    kmod
    strace
    lsof
    traceroute
    nmap
    openssl
    socat
    numactl
    stress-ng
    sysbench
    iperf3
    linuxPackages_latest.perf
    neovim
    tmux
    btop
    git
    tree
    uv
    lazygit
    rustc
    cargo
    gcc
  ];

  # uv needs basic libs to run downloaded python executables (.venv/bin/python)
  config.programs.nix-ld = {
    enable = true;
    libraries = with pkgs; [
      stdenv.cc.cc.lib
      zlib
      openssl
      curl
      libz
      glibc
    ];
  };

  config.environment = {
    variables = {
      CARGO_HOME = "$HOME/.cargo";
      TDX_QGS_SOCKET = "/var/run/tdx-qgs/qgs.socket";
    };
    extraInit = ''
      export PATH="$HOME/.cargo/bin:$PATH"
      export PATH="$HOME/.local/bin:$PATH"
    '';
  };

  config.nix.settings.experimental-features = [ "nix-command" "flakes" ];

  config.networking = {
    useNetworkd = true;
    enableIPv6 = false;
    firewall.enable = false;
  };

  config.boot.kernel.sysctl = {
    "net.ipv6.conf.all.disable_ipv6" = 1;
    "net.ipv6.conf.default.disable_ipv6" = 1;
    "net.ipv6.conf.lo.disable_ipv6" = 1;
  };

  config.services.openssh.settings.AllowTcpForwarding = true;

  # TDX attestation with QGS (converts TDREPORTs to signed quotes)
  config.services.tdx-attestation = {
    enable = true;
    vsockPort = 4050;
    enablePccs = true;
    useSecureCert = false;
    logLevel = "info";
    maxConcurrentRequests = 100;
    quoteTimeout = 30;
  };

  # Local PCCS with sops-managed API key
  config.services.sgx-dcap-pccs = {
    enable = true;
    port = 8081;
    listenAddress = "127.0.0.1";
    logLevel = "info";
    apiKeyFile = config.sops.secrets."intel-pcs-api-key".path;
  };

  # Sops secrets
  config.sops = {
    defaultSopsFile = ./secrets/ovh-tdx-development.yaml;
    age.keyFile = "/var/lib/sops-nix/key.txt";
    secrets."intel-pcs-api-key" = {
      restartUnits = [ "pccs.service" ];
      owner = config.services.sgx-dcap-pccs.user;
      group = config.services.sgx-dcap-pccs.group;
      mode = "0400";
    };
  };

  # MPA platform registration
  config.services.mpa-registration = {
    enable = true;
    proxyType = "direct";
    logLevel = "info";
    runOnBoot = true;
    enableManagementCli = true;
  };

  # VM testing variant
  config.virtualisation.vmVariant = {
    assertions = lib.mkForce [];

    virtualisation = {
      graphics = false;
      useDefaultFilesystems = true;
      diskSize = 8192;
      memorySize = 4096;
      cores = 4;
      forwardPorts = [
        { from = "host"; host.port = 2222; guest.port = 22; }
      ];
    };

    boot.kernelParams = lib.mkForce [
      "kvm_intel.tdx=1"
      "loglevel=7"
      "nohibernate"
      "console=ttyS0"
    ];

    boot.extraModprobeConfig = lib.mkForce "";
    disko.devices = lib.mkForce {};
    fileSystems = lib.mkForce {};
  };
}
