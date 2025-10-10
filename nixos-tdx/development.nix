{ config, pkgs, lib, qemu-tdx, tdx-qgs, ... }:

{
  imports = [ 
    ./common.nix 
    ./tdx-qgs-service.nix
  ];

  networking.hostName = "tdx-development";

  boot.kernelPackages = let
    linux_tdx_pkg = { fetchurl, buildLinux, ... } @ args:

      buildLinux (args // rec {
        version = "6.16.8";
        modDirVersion = version;


        src = pkgs.fetchurl {
          url = "mirror://kernel/linux/kernel/v6.x/linux-${version}.tar.xz";
          sha256 = "sha256-IxMRvXCE3DEplE0mu0O+b/g32oL7IQSmdwSuvKi/pp8=";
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

  # === TDX KERNEL PARAMETERS ===
  boot.kernelParams = [
    "kvm_intel.tdx=1"
    "loglevel=7"
    "nohibernate"
  ];

  # Performance CPU governor for consistent TDX guest performance
  powerManagement.cpuFreqGovernor = "performance";

  # SGX device permissions
  hardware.cpu.intel.sgx = {
    provision = {
      enable = true;
      mode = "0660";
      group = "sgx_prv";
    };
    enableDcapCompat = true;  # Create /dev/sgx/* symlinks
  };
  
  # Create SGX provisioning group
  users.groups.sgx_prv = {};

  # === DEVELOPMENT TOOLS ===
  environment.systemPackages = with pkgs; [
    qemu-tdx
    
    msr-tools
    dmidecode
    pciutils
    
    # Kernel & System utilities
    kmod
    strace
    lsof
    traceroute
    nmap
    openssl
    socat 
    numactl

    # Benchmarking
    stress-ng
    sysbench
    iperf3
    linuxPackages_latest.perf

    # Development Tools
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
  programs.nix-ld = {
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
 
  environment = {
    variables = {
      CARGO_HOME = "$HOME/.cargo";
      TDX_QGS_SOCKET = "/var/run/tdx-qgs/qgs.socket";
    };
    extraInit = ''
      export PATH="$HOME/.cargo/bin:$PATH"
      export PATH="$HOME/.local/bin:$PATH"
    '';
  };

  nix.settings.experimental-features = [ "nix-command" "flakes" ];
  networking.firewall.enable = false;

  services.openssh.settings.AllowTcpForwarding = true;  # Allow SSH Proxy-Hop into development guest-vm

  # === TDX-QGS SERVICE CONFIGURATION ===
  # 
  # TDX-QGS (TDX Quote Generation Service) converts TD Reports into Intel-signed quotes.
  # This is DIFFERENT from AESM (which is for SGX enclaves, not TDX guests).
  #
  # Service configuration is in ./tdx-qgs.nix
  # Socket location: /var/run/tdx-qgs/qgs.socket
  #
  # QEMU Configuration:
  #   -object tdx-guest,id=tdx0,quote-generation-socket=unix:/var/run/tdx-qgs/qgs.socket
  #
  # Verification:
  #   systemctl status tdx-qgs.service
  #   ls -la /var/run/tdx-qgs/qgs.socket
  #   ls -la /dev/sgx_*
  
  environment.etc."sgx_default_qcnl.conf".source = "${tdx-qgs}/etc/sgx_default_qcnl.conf";

  # === VM TESTING VARIANT ===
  virtualisation.vmVariant = {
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

    disko.devices = lib.mkForce {};
    fileSystems = lib.mkForce {};  
  };
}
