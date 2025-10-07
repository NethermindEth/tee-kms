{ config, pkgs, lib, qemu-tdx, ... }:

{
  imports = [ ./common.nix ];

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
    
    # 2M Hugepages for TDX guest performance
    "hugepagesz=2M" 
    "hugepages=32768"  # Allocate 64GB for hugepages
    "default_hugepagesz=2M"
  ];

  # Performance CPU governor for consistent TDX guest performance
  powerManagement.cpuFreqGovernor = "performance";

  # Mount 2M hugepages
  fileSystems."/dev/hugepages" = {
    device = "hugetlbfs";
    fsType = "hugetlbfs";
    options = [ "pagesize=2M" ];
  };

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
    # Adding cargo home so cargo install __ will work
    variables = {
      CARGO_HOME = "$HOME/.cargo";
    };
    # .cargo/bin is for cargo install -- .local/bin is for uv tool install
    extraInit = ''
      export PATH="$HOME/.cargo/bin:$PATH"
      export PATH="$HOME/.local/bin:$PATH"
    '';
  };

  nix.settings.experimental-features = [ "nix-command" "flakes" ];
  networking.firewall.enable = false;

  services.openssh.settings.AllowTcpForwarding = true;  # Allow SSH Proxy-Hop into development guest-vm

  # === VM TESTING VARIANT ===
  virtualisation.vmVariant = {
    virtualisation = {
      useDefaultFilesystems = true;
      diskSize = 8192;      # 8GB for development
      memorySize = 4096;    # 4GB RAM  
      cores = 4;            # Multi-core


      forwardPorts = [
        { from = "host"; host.port = 2222; guest.port = 22; }
      ];
    };

    disko.devices = lib.mkForce {};
    fileSystems = lib.mkForce {};  
  };
}
