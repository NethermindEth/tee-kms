{ config, lib, pkgs, ... }:

with lib;

let
  cfg = config.services.mpa-registration;

  mpaConfigFile = pkgs.writeText "mpa_registration.conf" ''
    ${optionalString (cfg.subscriptionKey != null) "subscription key = ${cfg.subscriptionKey}"}
    
    ${if cfg.proxyType == "manual" then ''
    proxy type  = manual
    proxy url   = ${cfg.proxyUrl}
    '' else if cfg.proxyType == "default" then ''
    proxy type  = default
    '' else ''
    proxy type  = direct
    ''}
    
    ${optionalString (cfg.uefiPath != null) "uefi path = ${cfg.uefiPath}"}
    log level = ${cfg.logLevel}
  '';

in {
  options.services.mpa-registration = {
    enable = mkEnableOption "Intel Multi-Package Registration Agent (MPA) for TDX/SGX platform registration";

    subscriptionKey = mkOption {
      type = types.nullOr types.str;
      default = null;
      description = "Optional subscription key for Intel platform registration service";
    };

    proxyType = mkOption {
      type = types.enum [ "direct" "default" "manual" ];
      default = "direct";
      description = "Proxy configuration: direct (no proxy), default (system proxy), manual (custom URL)";
    };

    proxyUrl = mkOption {
      type = types.str;
      default = "";
      example = "http://proxy.example.com:8080";
      description = "Proxy URL when proxyType is manual";
    };

    uefiPath = mkOption {
      type = types.nullOr types.path;
      default = null;
      example = "/var/opt/intel/sgx-ra-service/uefi";
      description = "Optional path for UEFI-related files";
    };

    logLevel = mkOption {
      type = types.enum [ "error" "warning" "info" "debug" ];
      default = "error";
      description = "MPA registration logging level (logs written to /var/log/mpa_registration.log)";
    };

    runOnBoot = mkOption {
      type = types.bool;
      default = true;
      description = "Run MPA registration automatically on system boot";
    };

    enableManagementCli = mkOption {
      type = types.bool;
      default = true;
      description = "Install mpa_manage CLI tool for checking registration status";
    };
  };

  config = mkIf cfg.enable {

    assertions = [
      {
        assertion = pkgs.stdenv.isx86_64;
        message = "MPA registration requires x86_64 architecture";
      }
      {
        assertion = cfg.proxyType != "manual" || cfg.proxyUrl != "";
        message = "proxyUrl must be set when proxyType is 'manual'";
      }
    ];

    warnings =
      optional (cfg.subscriptionKey != null)
        "MPA registration: subscriptionKey in plain text. Use secure secrets management." ++
      optional (cfg.logLevel == "debug")
        "MPA registration: debug logging may log sensitive information";

    environment.etc."mpa_registration.conf" = {
      source = mpaConfigFile;
      mode = "0600";
    };

    environment.systemPackages = mkIf cfg.enableManagementCli [
      pkgs.sgx-ra-service
    ];

    systemd.services.mpa-registration = mkIf cfg.runOnBoot {
      description = "Intel Multi-Package Registration Agent (MPA)";
      documentation = [
        "https://github.com/intel/SGXDataCenterAttestationPrimitives"
        "https://cc-enabling.trustedservices.intel.com/intel-tdx-enabling-guide/02/infrastructure_setup/#platform-registration"
      ];

      wants = [ "network-online.target" ];
      after = [ "network.target" "auditd.service" "network-online.target" ];
      wantedBy = [ "multi-user.target" ];

      unitConfig = {
        ConditionPathExists = [
          "/dev/sgx_enclave"
          "/dev/sgx_provision"
        ];
      };

      restartIfChanged = true;

      environment = {
        LD_LIBRARY_PATH = lib.makeLibraryPath [
          pkgs.libsgx-ra-uefi
          pkgs.libsgx-ra-network
          pkgs.curl
          pkgs.stdenv.cc.cc.lib
        ];
      };

      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.sgx-ra-service}/bin/mpa_registration";
        RemainAfterExit = false;
        
        StandardOutput = "journal";
        StandardError = "journal";
        SyslogIdentifier = "mpa-registration";
        
        LogsDirectory = "mpa-registration";
        StateDirectory = "mpa-registration";
        
        User = "root";
        Group = "root";
        
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        
        ReadWritePaths = [ "/var/log" ];
        ReadOnlyPaths = [ "/etc/mpa_registration.conf" ];
        
        SupplementaryGroups = [ "sgx_prv" "sgx" ];
        DeviceAllow = [
          "/dev/sgx_enclave rw"
          "/dev/sgx_provision rw"
        ];
        
        RestrictAddressFamilies = [ "AF_INET" "AF_INET6" ];
        
        ProtectKernelTunables = false;
        ProtectKernelModules = true;
        ProtectKernelLogs = true;
        ProtectControlGroups = true;
        
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;
        NoNewPrivileges = false;
        
        TimeoutStartSec = "5min";
      };

      preStart = ''
        for dev in sgx_enclave sgx_provision; do
          if [ ! -c /dev/$dev ]; then
            echo "ERROR: /dev/$dev not found. Is SGX/TDX enabled in BIOS?"
            exit 1
          fi
        done
        
        touch /var/log/mpa_registration.log
        chmod 600 /var/log/mpa_registration.log
      '';

      postStart = ''
        sleep 2
        
        if [ -f /var/log/mpa_registration.log ]; then
          if grep -q "passed successfully" /var/log/mpa_registration.log; then
            echo "Platform registration completed successfully"
          elif grep -q "ERROR" /var/log/mpa_registration.log; then
            echo "Platform registration encountered errors. Check /var/log/mpa_registration.log"
          fi
        fi
      '';
    };

    users.groups.sgx = {};
    users.groups.sgx_prv = {};

    services.udev.extraRules = ''
      SUBSYSTEM=="misc", KERNEL=="sgx_enclave", MODE="0660", GROUP="sgx"
      SUBSYSTEM=="misc", KERNEL=="sgx_provision", MODE="0660", GROUP="sgx_prv"
    '';

    services.logrotate.settings.mpa-registration = {
      files = [ "/var/log/mpa_registration.log" ];
      frequency = "weekly";
      rotate = 4;
      compress = true;
      missingok = true;
      notifempty = true;
      su = "root root";
    };
  };
}
