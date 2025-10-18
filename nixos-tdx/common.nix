{ config, pkgs, lib, ... }:

{
  # === OPTIONS ===
  options.host = {
    bootDrives = lib.mkOption {
      type = lib.types.attrs;
      description = "Boot drives configuration (primary/mirror)";
    };
    passthroughDrives = lib.mkOption {
      type = lib.types.listOf lib.types.attrs;
      default = [];
      description = "NVMe drives to passthrough to VMs";
    };
    extraAuthorizedKeys = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [];
      description = "Additional SSH keys for this host";
    };
  };

  # === ASSERTIONS ===
  config.assertions = [
    {
      assertion = builtins.pathExists "/dev/disk/by-id/${config.host.bootDrives.primary.id}";
      message = "Boot drive ${config.host.bootDrives.primary.id} not found - WRONG HOST!";
    }
    {
      assertion = builtins.pathExists "/dev/disk/by-id/${config.host.bootDrives.mirror.id}";
      message = "Mirror drive ${config.host.bootDrives.mirror.id} not found - WRONG HOST!";
    }
  ] ++ (map (drive: {
    assertion = builtins.pathExists "/dev/disk/by-id/${drive.id}";
    message = "Passthrough drive ${drive.id} not found - WRONG HOST!";
  }) config.host.passthroughDrives);

  # === SHARED BASE CONFIGURATION ===
  
  config.system.stateVersion = "25.05";
  config.time.timeZone = "UTC";
  config.i18n.defaultLocale = "en_US.UTF-8";

  # === USERS (ROOT ONLY - SSH KEY ACCESS) ===
  config.users = {
    mutableUsers = false;
    allowNoPasswordLogin = true;
    
    users.root = {
      openssh.authorizedKeys.keys = [
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIG0TA+6GXPF5JNx2gs86fPM2znIS1Yv6cUauUjjQhQdM devops@nethermind.io"
      ] ++ config.host.extraAuthorizedKeys;
      hashedPassword = "!";
      shell = pkgs.bash;
    };
  };

  # === SSH CONFIGURATION ===
  config.services.openssh = {
    enable = true;
    settings = {
      PasswordAuthentication = false;
      KbdInteractiveAuthentication = false;
      PermitRootLogin = "prohibit-password";
      X11Forwarding = false;
      GatewayPorts = "no";
      MaxAuthTries = 2;
      MaxStartups = "2:30:10";
      LoginGraceTime = 30;
      ClientAliveInterval = 300;
      ClientAliveCountMax = 2;
      Protocol = "2";
    };
  };

  # === BOOT LOADER ===
  config.boot.loader = {
    systemd-boot.enable = true;
    efi.canTouchEfiVariables = true;
  };

  # === HARDWARE ===
  config.hardware.cpu.intel.updateMicrocode = true;
}
