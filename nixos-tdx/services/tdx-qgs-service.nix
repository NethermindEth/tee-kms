{ config, pkgs, lib, tdx-qgs, ... }:

{
  # Create TDX-QGS socket directory
  systemd.tmpfiles.rules = [
    "d /var/run/tdx-qgs 0775 root sgx_prv -"
    "d /var/opt/qgsd 0750 root sgx_prv -"
  ];

  # TDX-QGS systemd service
  systemd.services.tdx-qgs = {
    description = "Intel TDX Quote Generation Service";
    after = [ "network.target" ];
    wantedBy = [ "multi-user.target" ];
    
    # Only start if SGX devices exist
    unitConfig = {
      ConditionPathExists = [
        "/dev/sgx_enclave"
        "/dev/sgx_provision"
      ];
    };

    serviceConfig = {
      Type = "forking";
      
      ExecStart = "${tdx-qgs}/bin/qgs";
      User = "root";
      Group = "sgx_prv";
      SupplementaryGroups = [ "sgx_prv" ];
      
      Restart = "on-failure";
      RestartSec = "15s";
      
      DevicePolicy = "closed";
      DeviceAllow = [
        "/dev/sgx_enclave rw"
        "/dev/sgx_provision rw"
        "/dev/sgx rw"
      ];
      
      # Security hardening
      NoNewPrivileges = true;
      PrivateTmp = true;
      ProtectSystem = "strict";
      ReadWritePaths = [ 
        "/var/run/tdx-qgs"
        "/var/opt/qgsd"
      ];

      Environment = [
        "CURL_CA_BUNDLE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt"
        "SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt"
        "OPENSSL_MODULES=${pkgs.openssl.out}/lib/ossl-modules"
      ];
    };
    
    preStart = ''
      # Ensure socket directory exists with correct permissions
      mkdir -p /var/run/tdx-qgs
      chown root:sgx_prv /var/run/tdx-qgs
      chmod 0775 /var/run/tdx-qgs
      
      # Ensure state directory exists
      mkdir -p /var/opt/qgsd
      chown root:sgx_prv /var/opt/qgsd
      chmod 0750 /var/opt/qgsd
      
      # WORKAROUND: Intel's prebuilt QCNL library has hardcoded paths to /tmp/_install/
      # Create symlinks to Nix OpenSSL in the private /tmp for this service
      mkdir -p /tmp/_install/lib64
      mkdir -p /tmp/_install/ssl/certs
      
      ln -sfn ${pkgs.openssl.out}/lib/ossl-modules /tmp/_install/lib64/ossl-modules
      ln -sfn ${pkgs.openssl.out}/lib/engines-3 /tmp/_install/lib64/engines-3
      ln -sfn ${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt /tmp/_install/ssl/cert.pem
      ln -sfn ${pkgs.cacert}/etc/ssl/certs /tmp/_install/ssl/certs
    '';
  };

  # Set environment variable for QEMU and other tools
  environment.variables.TDX_QGS_SOCKET = "/var/run/tdx-qgs/qgs.socket";
  
  # Ensure sgx_prv group exists (should already be created by SGX config)
  users.groups.sgx_prv = lib.mkDefault {};
  
  # Add tdx-qgs helper to system packages
  environment.systemPackages = [ tdx-qgs ];
}
