{ config, lib, pkgs, ... }:

let
  cfg = config.services.trustauthority;
  
  trustauthority-cli = pkgs.callPackage ./trustauthority-cli.nix {};
  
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
      type = lib.types.path;
      default = "/var/lib/trustauthority-secrets/api-key";
      description = "Path to file containing the Trust Authority API key";
    };
  };
  
  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ trustauthority-cli ];
    
    # Create config directory
    systemd.tmpfiles.rules = [
      "d /etc/trustauthority 0755 root root -"
      "d /var/lib/trustauthority-secrets 0700 root root -"
    ];
    
    # Generate config.json from template with API key substitution
    system.activationScripts.trustauthority-config = lib.stringAfter [ "etc" ] ''
      if [ -f ${cfg.apiKeyFile} ]; then
        API_KEY=$(cat ${cfg.apiKeyFile})
        ${pkgs.gnused}/bin/sed "s|@API_KEY@|$API_KEY|g" ${configFile} > /etc/trustauthority/config.json
        chmod 600 /etc/trustauthority/config.json
      else
        echo "Warning: Trust Authority API key file not found at ${cfg.apiKeyFile}"
        echo "Create it with: echo 'YOUR_API_KEY' > ${cfg.apiKeyFile} && chmod 600 ${cfg.apiKeyFile}"
      fi
    '';
  };
}
