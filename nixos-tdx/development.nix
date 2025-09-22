{ config, pkgs, lib, ... }:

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


  # === TDX KERNEL PARAMETERS ===
  # boot.kernelParams = [
    # "kvm_intel.tdx=1"
    # "intel_iommu=on" 
    # "iommu=pt"
    # "console=ttyS0,115200"
    # "console=tty0"
    # "loglevel=7"
  # ];

  # === DEVELOPMENT TOOLS ===
  environment.systemPackages = with pkgs; [
    # TDX-enabled QEMU
    qemu_kvm
    
    # Hardware debugging
    msr-tools
    dmidecode
    pciutils
    
    # Kernel utilities
    kmod
    
    # Development essentials
    neovim
    tmux
    btop
    git
    tree
  ];

  # === VM TESTING VARIANT ===
  virtualisation.vmVariant = {
    # Simple VM setup
    virtualisation = {
      useDefaultFilesystems = true;
      diskSize = 8192;      # 8GB for development
      memorySize = 4096;    # 4GB RAM  
      cores = 4;            # Multi-core
    };

    disko.devices = lib.mkForce {};
    fileSystems = lib.mkForce {};  
  };
}
