{ config, lib, pkgs, ... }:

with lib;

let
  cfg = config.services.tdx-attestation;

in {
  options.services.tdx-attestation = {
    enable = mkEnableOption "Intel TDX Quote Generation Service for remote attestation";

    vsockPort = mkOption {
      type = types.port;
      default = 4050;
      description = "Vsock port for guest-to-host QGS communication";
    };

    pccsUrl = mkOption {
      type = types.str;
      default = "https://api.trustedservices.intel.com/sgx/certification/v4/";
      example = "https://localhost:8081/sgx/certification/v4/";
      description = "PCCS URL for attestation collateral (PCK certificates, TCB info, CRLs)";
    };

    useSecureCert = mkOption {
      type = types.bool;
      default = true;
      description = "Verify PCCS TLS certificate (disable only for self-signed certs in testing)";
    };

    logLevel = mkOption {
      type = types.enum [ "error" "warning" "info" "debug" ];
      default = "info";
      description = "TDX QGS service log level";
    };

    maxConcurrentRequests = mkOption {
      type = types.int;
      default = 100;
      description = "Maximum concurrent quote generation requests";
    };

    quoteTimeout = mkOption {
      type = types.int;
      default = 30;
      description = "Quote generation timeout in seconds";
    };

    enablePccs = mkOption {
      type = types.bool;
      default = true;
      description = "Enable local PCCS (required for QGS to generate quotes)";
    };
  };

  config = mkIf cfg.enable {

    services.sgx-dcap-pccs = mkIf cfg.enablePccs {
      enable = true;
    };

    assertions = [
      {
        assertion = pkgs.stdenv.isx86_64;
        message = "TDX attestation requires x86_64 architecture";
      }
      {
        assertion = (config.boot.kernelPackages.kernel.version or "") != "";
        message = "Kernel version could not be determined";
      }
    ];

    warnings =
      optional (!cfg.useSecureCert)
        "TDX attestation: TLS certificate verification disabled (insecure for production)" ++
      optional (cfg.maxConcurrentRequests > 500)
        "TDX attestation: Very high maxConcurrentRequests (${toString cfg.maxConcurrentRequests}) may cause resource exhaustion";

    users.users.qgsd = {
      isSystemUser = true;
      group = "qgsd";
      description = "Intel TDX Quote Generation Service";
      home = "/var/opt/qgsd";
      createHome = true;
      shell = "${pkgs.shadow}/sbin/nologin";
      extraGroups = [ "sgx_prv" "sgx" ];
    };

    users.groups.qgsd = {};
    users.groups.sgx = {};
    users.groups.sgx_prv = {};

    systemd.tmpfiles.rules = [
      "d /var/opt/qgsd 0755 qgsd qgsd -"
    ];

    environment.etc."qgs.conf".text = ''
      port = ${toString cfg.vsockPort}
      number_threads = 4
    '';

    environment.etc."sgx_default_qcnl.conf".text = 
      let
        effectivePccsUrl = 
          if cfg.enablePccs 
          then "https://localhost:${toString config.services.sgx-dcap-pccs.port}/sgx/certification/v4/"
          else cfg.pccsUrl;
      in builtins.toJSON {
        pccs_url = effectivePccsUrl;
        use_secure_cert = cfg.useSecureCert;
        retry_times = 6;
        retry_delay = 10;
        local_pck_url_cache_expire_hours = 24;
        collateral_cache_expire_hours = 168;
        verify_collateral_cache_expire_hours = 168;
        custom_request_options = {
          get_cert = { headers = {}; };
          get_collateral = { headers = {}; };
        };
      };

    environment.systemPackages = [
      pkgs.libsgx-dcap-ql
      pkgs.libsgx-dcap-default-qpl
      pkgs.sgx-enclaves
      pkgs.tdx-qgs-daemon
    ];

    systemd.services.qgsd = {
      description = "Intel SGX DCAP Quote Generation Service";
      documentation = [
        "https://github.com/intel/SGXDataCenterAttestationPrimitives"
        "https://www.intel.com/content/www/us/en/developer/articles/technical/intel-trust-domain-extensions.html"
      ];

      after = [ "network.target" ];
      wantedBy = [ "multi-user.target" ];

      unitConfig = {
        ConditionPathExists = [
          "/dev/sgx_enclave"
          "/dev/sgx_provision"
          "/dev/sgx_vepc"
        ];
      };

      restartIfChanged = true;

      environment = {
        LD_LIBRARY_PATH = lib.makeLibraryPath [
          pkgs.libsgx-dcap-ql
          pkgs.libsgx-dcap-default-qpl
          pkgs.libsgx-tdx-logic
          pkgs.libsgx-qe3-logic
          pkgs.libsgx-pce-logic
          pkgs.libsgx-urts
          pkgs.libsgx-enclave-common
          pkgs.sgx-enclaves
          pkgs.openssl
          pkgs.protobuf
          pkgs.curl
          pkgs.boost183
          pkgs.systemd
          pkgs.stdenv.cc.cc.lib
        ];

        QGS_LOG_LEVEL = cfg.logLevel;
      };

      serviceConfig = {
        Type = "forking";
        ExecStart = "${pkgs.tdx-qgs}/bin/qgs";
        Restart = "on-failure";
        RestartSec = "5s";

        WorkingDirectory = "/var/opt/qgsd";
        User = "qgsd";
        Group = "qgsd";
        SupplementaryGroups = [ "sgx_prv" "sgx" ];

        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;

        ReadWritePaths = [ "/var/opt/qgsd" ];
        ReadOnlyPaths = [ "/etc/qgs.conf" "/etc/sgx_default_qcnl.conf" ];

        LimitNOFILE = 65536;
        LimitNPROC = 512;
        LimitCORE = 0;

        DeviceAllow = [
          "/dev/sgx_enclave rw"
          "/dev/sgx_provision rw"
          "/dev/sgx_vepc rw"
        ];

        AmbientCapabilities = [];
        CapabilityBoundingSet = [];

        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectKernelLogs = true;
        ProtectControlGroups = true;

        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" "AF_VSOCK" ];
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;

        SystemCallFilter = [
          "@system-service"
          "~@privileged"
          "~@resources"
        ];

        StandardOutput = "journal";
        StandardError = "journal";
        SyslogIdentifier = "qgsd";
      };

      preStart = ''
        for dev in sgx_enclave sgx_provision sgx_vepc; do
          if [ ! -c /dev/$dev ]; then
            echo "ERROR: /dev/$dev not found. Is SGX/TDX enabled in BIOS?"
            exit 1
          fi
        done

        if [ ! -d "${pkgs.sgx-enclaves}/lib" ]; then
          echo "ERROR: Intel SGX enclaves not found at ${pkgs.sgx-enclaves}/lib"
          exit 1
        fi
      '';
    };

    services.udev.extraRules = ''
      SUBSYSTEM=="misc", KERNEL=="sgx_enclave", MODE="0660", GROUP="sgx", TAG+="systemd"
      SUBSYSTEM=="misc", KERNEL=="sgx_provision", MODE="0660", GROUP="sgx_prv", TAG+="systemd"
      SUBSYSTEM=="misc", KERNEL=="sgx_vepc", MODE="0660", GROUP="sgx", TAG+="systemd"
      SUBSYSTEM=="misc", KERNEL=="sgx_*", TAG+="systemd", ENV{SYSTEMD_WANTS}+="qgsd.service"
    '';

    hardware.cpu.intel.sgx = {
      provision = {
        enable = true;
        mode = "0660";
        group = "sgx_prv";
      };
      enableDcapCompat = mkDefault true;
    };
  };
}
