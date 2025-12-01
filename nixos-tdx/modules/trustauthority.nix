{ config, lib, pkgs, ... }:

let
  cfg = config.services.trustauthority;
  
  # trustauthority-cli now comes from pkgs overlay
  
  regionConfig = {
    us = {
      portalUrl = "https://portal.trustauthority.intel.com";
      apiUrl = "https://api.trustauthority.intel.com";
    };
    eu = {
      portalUrl = "https://portal.eu.trustauthority.intel.com";
      apiUrl = "https://api.eu.trustauthority.intel.com";
    };
  };
  
  configFile = pkgs.writeText "trustauthority-config.json" (builtins.toJSON {
    trustauthority_url = regionConfig.${cfg.region}.portalUrl;
    trustauthority_api_url = regionConfig.${cfg.region}.apiUrl;
    trustauthority_api_key = "@API_KEY@";
  });

in {
  options.services.trustauthority = {
    enable = lib.mkEnableOption "Intel Trust Authority attestation service";
    
    region = lib.mkOption {
      type = lib.types.enum [ "us" "eu" ];
      default = "us";
      description = "Intel Trust Authority region (us or eu)";
    };
    
    apiKeyFile = lib.mkOption {
      type = lib.types.nullOr lib.types.path;
      default = null;
      example = "/run/secrets/intel-trust-authority-api-key";
      description = ''
        Path to file containing the Trust Authority API key.
        Recommended: Use sops-nix to manage this secret securely.
        Example: config.sops.secrets."intel-trust-authority-api-key".path
      '';
    };
    
    apiKey = lib.mkOption {
      type = lib.types.str;
      default = "";
      description = ''
        Trust Authority API key (plaintext - INSECURE, for testing only).
        Use apiKeyFile with sops-nix for production deployments.
      '';
    };
  };
  
  config = lib.mkIf cfg.enable {
    # Validation: At least one API key source must be provided
    assertions = [
      {
        assertion = cfg.apiKeyFile != null || cfg.apiKey != "";
        message = ''
          Intel Trust Authority requires an API key.
          Either set services.trustauthority.apiKeyFile (recommended with sops-nix)
          or services.trustauthority.apiKey (insecure, testing only).
        '';
      }
    ];
    
    environment.systemPackages = [ pkgs.trustauthority-cli ];
    
    # Create config directory
    systemd.tmpfiles.rules = [
      "d /etc/trustauthority 0755 root root -"
    ];
    
    # Generate config.json from template with API key substitution
    system.activationScripts.trustauthority-config = lib.stringAfter [ "etc" ] ''
      # === API KEY INJECTION ===
      # Read API key from file or use inline value
      API_KEY=""
      
      ${lib.optionalString (cfg.apiKeyFile != null) ''
        if [ -f "${cfg.apiKeyFile}" ]; then
          API_KEY=$(cat "${cfg.apiKeyFile}" | tr -d '\n')
          echo "Trust Authority: Using API key from file: ${cfg.apiKeyFile}"
        else
          echo "ERROR: Trust Authority API key file not found: ${cfg.apiKeyFile}" >&2
          exit 1
        fi
      ''}
      
      ${lib.optionalString (cfg.apiKeyFile == null && cfg.apiKey != "") ''
        API_KEY="${cfg.apiKey}"
        echo "WARNING: Trust Authority using plaintext API key (insecure)" >&2
      ''}
      
      # Validate API key is not empty
      if [ -z "$API_KEY" ]; then
        echo "ERROR: Trust Authority API key is empty" >&2
        exit 1
      fi
      
      # Generate final config with API key injected
      ${pkgs.gnused}/bin/sed "s|@API_KEY@|$API_KEY|g" ${configFile} > /etc/trustauthority/config.json
      
      # Set restrictive permissions (readable only by root)
      chmod 600 /etc/trustauthority/config.json
      chown root:root /etc/trustauthority/config.json
      
      echo "Trust Authority config generated: /etc/trustauthority/config.json"
    '';
  };
}
