{ config, lib, pkgs, ... }:

with lib;

let
  cfg = config.services.sgx-dcap-pccs;

  pccsConfigTemplate = {
    HTTPS_PORT = cfg.port;
    hosts = cfg.listenAddress;
    uri = "https://api.trustedservices.intel.com/sgx/certification/v4/";
    ApiKey = ""; # Placeholder - will be replaced by preStart script
    proxy = "";
    RefreshSchedule = "0 0 1 * * *";  # Daily at 1 AM
    UserTokenHash = "";
    AdminTokenHash = "";
    CachingFillMode = "LAZY";
    OPENSSL_FIPS_MODE = false;
    LogLevel = cfg.logLevel;
    DB_CONFIG = "sqlite";
    sqlite = {
      database = "pckcache";
      username = "pccs";
      password = "";
      options = {
        host = "localhost";
        dialect = "sqlite";
        pool = {
          max = 5;
          min = 0;
          acquire = 30000;
          idle = 10000;
        };
        define = {
          freezeTableName = true;
        };
        logging = false;
        storage = "${cfg.dataDir}/pckcache.db";
      };
    };
  };

in {
  options.services.sgx-dcap-pccs = {
    enable = mkEnableOption "Intel SGX DCAP Provisioning Certificate Caching Service";

    port = mkOption {
      type = types.port;
      default = 8081;
      description = "Port for PCCS HTTPS service";
    };

    listenAddress = mkOption {
      type = types.str;
      default = "127.0.0.1";
      example = "0.0.0.0";
      description = "Listen address (use 0.0.0.0 for external connections, 127.0.0.1 for localhost)";
    };

    apiKey = mkOption {
      type = types.str;
      default = "";
      description = "Intel PCS API key (WARNING: plain text in Nix store, use apiKeyFile instead)";
    };

    apiKeyFile = mkOption {
      type = types.nullOr types.path;
      default = null;
      example = "/run/secrets/intel-pcs-api-key";
      description = "Path to file containing Intel PCS API key (recommended, supports sops-nix)";
    };

    logLevel = mkOption {
      type = types.enum [ "error" "warn" "info" "debug" ];
      default = "info";
      description = "PCCS logging level";
    };

    dataDir = mkOption {
      type = types.path;
      default = "/var/lib/sgx-dcap-pccs";
      description = "PCCS data directory (database, cache)";
    };

    user = mkOption {
      type = types.str;
      default = "pccs";
      description = "User account for PCCS";
    };

    group = mkOption {
      type = types.str;
      default = "pccs";
      description = "Group for PCCS";
    };
  };

  config = mkIf cfg.enable {

    assertions = [
      {
        assertion = pkgs.stdenv.isx86_64;
        message = "SGX DCAP PCCS requires x86_64 architecture";
      }
    ];

    users.users.${cfg.user} = {
      isSystemUser = true;
      group = cfg.group;
      description = "SGX DCAP PCCS service user";
      home = cfg.dataDir;
    };

    users.groups.${cfg.group} = {};

    environment.systemPackages = [ pkgs.sgx-dcap-pccs ];

    environment.etc."sgx-dcap-pccs/default.json.template" = {
      mode = "0644";
      text = builtins.toJSON pccsConfigTemplate;
    };

    systemd.services.pccs = {
      description = "Intel SGX DCAP Provisioning Certificate Caching Service";
      documentation = [
        "https://github.com/intel/SGXDataCenterAttestationPrimitives"
        "https://download.01.org/intel-sgx/latest/dcap-latest/linux/docs/"
      ];

      after = [ "network.target" ];
      wantedBy = [ "multi-user.target" ];

      preStart = ''
        mkdir -p ${cfg.dataDir}/{config,logs,ssl_key}
        chown -R ${cfg.user}:${cfg.group} ${cfg.dataDir}
        
        API_KEY=""
        ${optionalString (cfg.apiKeyFile != null) ''
          if [ -f "${cfg.apiKeyFile}" ]; then
            API_KEY=$(cat "${cfg.apiKeyFile}" | tr -d '\n')
          else
            echo "ERROR: API key file not found: ${cfg.apiKeyFile}"
            exit 1
          fi
        ''}
        ${optionalString (cfg.apiKeyFile == null && cfg.apiKey != "") ''
          API_KEY="${cfg.apiKey}"
        ''}
        
        if [ -z "$API_KEY" ]; then
          echo "ERROR: Intel PCS API key required (set apiKeyFile or apiKey)"
          exit 1
        fi
        
        ${pkgs.jq}/bin/jq --arg apikey "$API_KEY" \
          '.ApiKey = $apikey' \
          /etc/sgx-dcap-pccs/default.json.template \
          > ${cfg.dataDir}/config/default.json
        
        ln -sf ${cfg.dataDir}/config/default.json ${cfg.dataDir}/config/production.json
        
        chmod 640 ${cfg.dataDir}/config/default.json
        chown ${cfg.user}:${cfg.group} ${cfg.dataDir}/config/default.json
        
        ln -sfn ${pkgs.sgx-dcap-pccs}/lib/node_modules/PCCS/migrations ${cfg.dataDir}/migrations
        
        if [ ! -f ${cfg.dataDir}/ssl_key/private.pem ] || [ ! -f ${cfg.dataDir}/ssl_key/file.crt ]; then
          ${pkgs.openssl}/bin/openssl genrsa -out ${cfg.dataDir}/ssl_key/private.pem 2048
          
          ${pkgs.openssl}/bin/openssl req -new \
            -key ${cfg.dataDir}/ssl_key/private.pem \
            -out ${cfg.dataDir}/ssl_key/csr.pem \
            -subj "/C=US/ST=State/L=City/O=Intel/CN=localhost"
          
          ${pkgs.openssl}/bin/openssl x509 -req -days 365 \
            -in ${cfg.dataDir}/ssl_key/csr.pem \
            -signkey ${cfg.dataDir}/ssl_key/private.pem \
            -out ${cfg.dataDir}/ssl_key/file.crt
          
          chown ${cfg.user}:${cfg.group} ${cfg.dataDir}/ssl_key/*
          chmod 600 ${cfg.dataDir}/ssl_key/private.pem
          chmod 644 ${cfg.dataDir}/ssl_key/file.crt
        fi
      '';

      serviceConfig = {
        Type = "simple";
        User = cfg.user;
        Group = cfg.group;
        StateDirectory = "sgx-dcap-pccs";
        WorkingDirectory = cfg.dataDir;
        
        ExecStart = "${pkgs.sgx-dcap-pccs}/bin/pccs";
        
        Environment = [
          "NODE_ENV=production"
          "PCCS_LOG_DIR=${cfg.dataDir}/logs"
          "NODE_CONFIG_DIR=${cfg.dataDir}/config"
          "NODE_PATH=${pkgs.sgx-dcap-pccs}/lib/node_modules"
        ];
        
        Restart = "on-failure";
        RestartSec = "5s";

        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        
        ReadWritePaths = [ cfg.dataDir ];
        ReadOnlyPaths = [ "/etc/sgx-dcap-pccs" ];

        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" ];

        LimitNOFILE = 65536;
        LimitNPROC = 512;

        StandardOutput = "journal";
        StandardError = "journal";
        SyslogIdentifier = "pccs";
      };

      postStart = ''
        for i in {1..30}; do
          if ${pkgs.netcat}/bin/nc -z ${cfg.listenAddress} ${toString cfg.port} 2>/dev/null; then
            exit 0
          fi
          sleep 1
        done
        echo "PCCS did not start within 30 seconds"
        exit 1
      '';
    };

    networking.firewall.allowedTCPPorts = mkIf (cfg.listenAddress != "127.0.0.1" && cfg.listenAddress != "localhost") [
      cfg.port
    ];
  };
}
