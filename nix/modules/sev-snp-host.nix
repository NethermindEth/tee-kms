# AMD SEV-SNP Host Module
#
# Configures a NixOS host for AMD SEV-SNP (Secure Encrypted Virtualization -
# Secure Nested Paging) confidential computing.
#
# Includes:
#   - Kernel configuration for SEV-SNP (mem_encrypt, kvm_amd.sev_snp)
#   - VCEK certificate cache management via snphost
#   - SEV device permissions and udev rules
#   - GHCB certificate blob generation for QEMU
#
# Requirements:
#   - AMD EPYC Milan (7003) or Genoa (9004) processor
#   - Linux kernel 6.11+ (mainline SEV-SNP support)
#   - BIOS: SNP Support enabled, SNP Memory Coverage = Auto
#
# Usage:
#   services.sev-snp-host = {
#     enable = true;
#     attestation.enable = true;
#   };

{ config, lib, pkgs, ... }:

with lib;

let
  cfg = config.services.sev-snp-host;

  # Script to fetch and cache VCEK certificates from AMD KDS
  fetchCertsScript = pkgs.writeShellScript "sev-snp-fetch-certs" ''
    set -euo pipefail

    CERT_DIR="${cfg.attestation.certCachePath}/certs"
    GHCB_FILE="${cfg.attestation.certCachePath}/ghcb-certs.bin"

    echo "=== AMD SEV-SNP Certificate Management ==="

    # Check platform status
    echo "Checking SEV-SNP platform status..."
    if ! ${pkgs.snphost}/bin/snphost ok; then
      echo "ERROR: Platform not in valid SNP state"
      echo "Verify BIOS settings: SNP Support = Enabled, SNP Memory Coverage = Auto"
      exit 1
    fi

    # Create certificate directory
    mkdir -p "$CERT_DIR"

    # Fetch ARK and ASK certificates (AMD Root Key / AMD Signing Key)
    echo "Fetching AMD certificate chain (ARK/ASK)..."
    ${pkgs.snphost}/bin/snphost fetch ca pem "$CERT_DIR"

    # Fetch VCEK certificate (Versioned Chip Endorsement Key)
    # This is specific to the chip ID and current TCB version
    echo "Fetching VCEK certificate for current TCB..."
    ${pkgs.snphost}/bin/snphost fetch vek pem "$CERT_DIR"

    # Verify the certificate chain
    echo "Verifying certificate chain integrity..."
    ${pkgs.snphost}/bin/snphost verify "$CERT_DIR"

    # Generate GHCB certificate blob for QEMU
    echo "Generating GHCB certificate blob..."
    ${pkgs.snphost}/bin/snphost import "$CERT_DIR" "$GHCB_FILE"

    # Set permissions
    chown -R root:${cfg.sevGroup} "${cfg.attestation.certCachePath}"
    chmod 750 "${cfg.attestation.certCachePath}"
    chmod 640 "$GHCB_FILE"

    echo "=== Certificate update complete ==="
    echo "GHCB blob: $GHCB_FILE"
    ls -la "$CERT_DIR"
  '';

in {
  options.services.sev-snp-host = {
    enable = mkEnableOption "AMD SEV-SNP confidential computing host";

    # ==========================================================================
    # Kernel Configuration
    # ==========================================================================

    kernel = {
      package = mkOption {
        type = types.nullOr types.raw;
        default = null;
        description = ''
          Kernel package to use. Must be Linux 6.11+ for mainline SEV-SNP support.
          If null, uses pkgs.linuxPackages_latest.
        '';
      };

      extraParams = mkOption {
        type = types.listOf types.str;
        default = [ ];
        example = [ "iommu=pt" ];
        description = "Additional kernel boot parameters";
      };
    };

    # ==========================================================================
    # Attestation Configuration
    # ==========================================================================

    attestation = {
      enable = mkOption {
        type = types.bool;
        default = true;
        description = ''
          Enable VCEK certificate management.
          When enabled, certificates are fetched from AMD KDS and cached locally.
        '';
      };

      certCachePath = mkOption {
        type = types.path;
        default = "/var/lib/amd-sev";
        description = "Directory for caching VCEK certificates";
      };

      refreshSchedule = mkOption {
        type = types.str;
        default = "weekly";
        example = "daily";
        description = ''
          How often to refresh VCEK certificates from AMD KDS.
          Uses systemd calendar syntax.
        '';
      };

      refreshOnTcbChange = mkOption {
        type = types.bool;
        default = true;
        description = ''
          Automatically refresh certificates when TCB version changes
          (e.g., after firmware/microcode update).
        '';
      };
    };

    # ==========================================================================
    # Device Permissions
    # ==========================================================================

    sevGroup = mkOption {
      type = types.str;
      default = "sev";
      description = "Group with access to /dev/sev device";
    };

    sevUsers = mkOption {
      type = types.listOf types.str;
      default = [ ];
      example = [ "qemu" "libvirtd" ];
      description = "Users to add to the SEV group";
    };

    # ==========================================================================
    # Guest Configuration Defaults
    # ==========================================================================

    guestDefaults = {
      policy = mkOption {
        type = types.str;
        default = "0x30000";
        description = ''
          Default SNP guest policy bitmask.
          0x30000 = Production (Debug disabled, Migration disabled)
          0x10000 = Debug enabled (insecure, for development only)
        '';
      };

      cbitpos = mkOption {
        type = types.int;
        default = 51;
        description = "C-bit position for memory encryption (usually 51 on Milan/Genoa)";
      };

      reducedPhysBits = mkOption {
        type = types.int;
        default = 1;
        description = "Number of physical address bits used for encryption metadata";
      };
    };
  };

  # ============================================================================
  # Implementation
  # ============================================================================

  config = mkIf cfg.enable {

    # ==========================================================================
    # Assertions
    # ==========================================================================

    assertions = [
      {
        assertion = pkgs.stdenv.isx86_64;
        message = "SEV-SNP requires x86_64 architecture";
      }
    ];

    warnings = mkIf (cfg.guestDefaults.policy == "0x10000") [
      "SEV-SNP: Debug policy enabled (0x10000). This is insecure for production!"
    ];

    # ==========================================================================
    # Kernel Configuration
    # ==========================================================================

    boot.kernelPackages = mkIf (cfg.kernel.package != null) cfg.kernel.package;

    boot.kernelParams = [
      # Enable memory encryption
      "mem_encrypt=on"

      # Enable SEV, SEV-ES, and SEV-SNP in KVM
      "kvm_amd.sev=1"
      "kvm_amd.sev_es=1"
      "kvm_amd.sev_snp=1"

      # IOMMU passthrough mode (required for SEV-SNP)
      "iommu=pt"
    ] ++ cfg.kernel.extraParams;

    boot.kernelModules = [
      "kvm-amd"  # KVM with AMD virtualization
      "ccp"      # Cryptographic Coprocessor (PSP/ASP interface)
    ];

    # AMD microcode updates
    hardware.cpu.amd.updateMicrocode = mkDefault true;

    # ==========================================================================
    # Users and Groups
    # ==========================================================================

    users.groups.${cfg.sevGroup} = { };

    users.users = mkMerge (map (user: {
      ${user}.extraGroups = [ cfg.sevGroup ];
    }) cfg.sevUsers);

    # ==========================================================================
    # Udev Rules
    # ==========================================================================

    services.udev.extraRules = ''
      # AMD SEV device - allows guest key management
      KERNEL=="sev", OWNER="root", GROUP="${cfg.sevGroup}", MODE="0660", TAG+="systemd"

      # vhost-vsock for attestation communication
      KERNEL=="vhost-vsock", OWNER="root", GROUP="${cfg.sevGroup}", MODE="0660"
    '';

    # ==========================================================================
    # Certificate Management Service
    # ==========================================================================

    systemd.tmpfiles.rules = mkIf cfg.attestation.enable [
      "d ${cfg.attestation.certCachePath} 0750 root ${cfg.sevGroup} -"
      "d ${cfg.attestation.certCachePath}/certs 0750 root ${cfg.sevGroup} -"
    ];

    systemd.services.sev-snp-certs = mkIf cfg.attestation.enable {
      description = "AMD SEV-SNP Certificate Cache Manager";
      documentation = [
        "https://github.com/virtee/snphost"
        "https://www.amd.com/en/developer/sev.html"
      ];

      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      wantedBy = [ "multi-user.target" ];

      path = [ pkgs.snphost ];

      serviceConfig = {
        Type = "oneshot";
        ExecStart = fetchCertsScript;
        RemainAfterExit = true;

        # Run as root to access /dev/sev
        User = "root";
        Group = "root";

        # State management
        StateDirectory = "amd-sev";

        # Security hardening
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        ReadWritePaths = [ cfg.attestation.certCachePath ];

        # Allow network for AMD KDS
        RestrictAddressFamilies = [ "AF_INET" "AF_INET6" "AF_UNIX" ];

        # Device access
        DeviceAllow = [ "/dev/sev rw" ];

        # Logging
        StandardOutput = "journal";
        StandardError = "journal";
        SyslogIdentifier = "sev-snp-certs";
      };
    };

    # Periodic certificate refresh
    systemd.timers.sev-snp-certs = mkIf cfg.attestation.enable {
      description = "Periodic AMD SEV-SNP certificate refresh";
      wantedBy = [ "timers.target" ];

      timerConfig = {
        OnCalendar = cfg.attestation.refreshSchedule;
        Persistent = true;
        RandomizedDelaySec = "1h";
      };
    };

    # ==========================================================================
    # Packages
    # ==========================================================================

    environment.systemPackages = [
      # AMD SEV-SNP management tool
      pkgs.snphost

      # QEMU with SEV-SNP support
      (pkgs.qemu-coco.override {
        sevSnpSupport = true;
        vfioPassthrough = true;
      })
    ];

    # ==========================================================================
    # Environment Variables
    # ==========================================================================

    environment.variables = mkIf cfg.attestation.enable {
      # Point QEMU to the GHCB certificate blob
      SEV_SNP_CERTS = "${cfg.attestation.certCachePath}/ghcb-certs.bin";
    };
  };
}
