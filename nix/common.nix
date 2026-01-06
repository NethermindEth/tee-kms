{ config, pkgs, lib, ... }:

{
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

  config.system.preSwitchChecks = {
    verify-boot-drives = ''
      echo "Verifying boot drives..."
      for drive in "${config.host.bootDrives.primary.id}" "${config.host.bootDrives.mirror.id}"; do
        if [ ! -e "/dev/disk/by-id/$drive" ]; then
          echo "DEPLOYMENT ABORTED: Boot drive not found: $drive"
          exit 1
        fi
        echo "Boot drive verified: $drive"
      done
    '';
  };

  config.system.stateVersion = "25.05";
  config.time.timeZone = "UTC";
  config.i18n.defaultLocale = "en_US.UTF-8";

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

  config.boot.loader = {
    systemd-boot.enable = true;
    efi.canTouchEfiVariables = true;
  };

  config.hardware.cpu.intel.updateMicrocode = true;

  # VFIO PCI passthrough
  config.boot.kernelModules = lib.mkIf (config.host.passthroughDrives != []) [ "vfio-pci" ];

  config.systemd.services.vfio-nvme-unbind = lib.mkIf (config.host.passthroughDrives != []) {
    description = "Unbind NVMe devices for VFIO passthrough";
    wantedBy = [ "multi-user.target" ];
    after = [ "systemd-modules-load.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      PCI_ADDRS=(${lib.concatMapStringsSep " " (drive: ''"${drive.pciAddress}"'') config.host.passthroughDrives})
  
      for PCI_ADDR in "''${PCI_ADDRS[@]}"; do
        echo "vfio-pci" > /sys/bus/pci/devices/$PCI_ADDR/driver_override
    
        if [ -e /sys/bus/pci/devices/$PCI_ADDR/driver ]; then
          CURRENT_DRIVER=$(basename $(readlink /sys/bus/pci/devices/$PCI_ADDR/driver))
          if [ "$CURRENT_DRIVER" = "vfio-pci" ]; then
            continue
          fi
          echo $PCI_ADDR > /sys/bus/pci/devices/$PCI_ADDR/driver/unbind
        fi
    
        echo $PCI_ADDR > /sys/bus/pci/drivers_probe
      done
    '';
  };
}
