{ config, pkgs, lib, ... }:

{
  # === SHARED BASE CONFIGURATION ===
  
  system.stateVersion = "25.05";
  time.timeZone = "UTC";
  i18n.defaultLocale = "en_US.UTF-8";

  # === USERS (ROOT ONLY - SSH KEY ACCESS) ===
  users = {
    mutableUsers = false;
    allowNoPasswordLogin = true;
    
    users.root = {
      openssh.authorizedKeys.keys = [
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIG0TA+6GXPF5JNx2gs86fPM2znIS1Yv6cUauUjjQhQdM devops@nethermind.io"
        "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQCeL9rTmgBTq9HF0MlADdEVh2ViHVmrO9JDMw+c4XUATm/5Fz2PQyjfiZetwtTzrnqb5zidVbwJiryAueGu39BYq95FK3kWsXpFz0CNnl2UkhwKbFxSTuWB+rD+rYCSSy+HLidcNxqLJkdeTRb5QTJYY5rkGO+1eLIiObI4MrTIpiNJKfc0uBcqh8H7wus28lXiqCMtSNVYknVX0UmC4FH8EGnNCKdJcHCLFfvme6crU1AzAuzg1RXRATfaTzcgwBJELOqR//+DabamH22EicVE64+p0Ldl6rMj/l2ugh1qcbnolXowZJS9987R/y2jSjfaAaCEoP4lYb7DvaOZQWVtmZnFxbmk0o6L4vIcpFymMWGH5MOePBiEbWRUl4C3HijtBV/TEdmEDbZ6Kkthf+lHhVd8ndyK2wPWVfZup6WYWwZIWBYyJgLUiU8tETFh5Fu5j6IlKFb6EEnTuTH6t3/q3ppeyJMJr5JeG/X/0xxD5ZB5mVEBJWNlGA8/tbgPx2c= jinsuk@bagjinseog-ui-MacBookPro.local"
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHlesQZ1Z4xARl7yN72VgZTa4KDpNfyxfPMnEvF01F2K “login”"

        # Nethermind Employee Keys
        "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAACAQDgDA8a/EFrgf2Vzr7+Qnh1UBzu/l5xX1e/vMtNs1hiwdPCfjv/MisPidTlvU5X1tUvAGUZodX871FdnNX1EfRbWxX2kvURaM0GPJRhzCI+vmohH365qix4/HDUCVCFMGwDV8J6n3SgOYoOfGTOaFt+Q1Xmw8hHQfGOdxrh2AYWsGEjOhen4lPhZVDKzUB6+ZQmFnDWS9nd7ds8YOJ6ryxgdEICaD+rPSCDaRDJy5iHM4hyNITTm50pCR+oeYZ1Ay8q5ec3XEmpFGQSw4Roz5LV95TIfb0U7In8TTPGFrIPkxsvrEhBIdAVTcJXctHC4Ei2kOCAz0ArM0qA/L/Lpu7BNb/7eNHICEekTGx7v2tPqiE8+zTU8r7P2f5jWLcVYcJX8Xmj9xzBccR8Jo21+oujwo9Z2Yae94cdDkQeSQpASi/lZo7u7X7dfmUU70pypaDJhNwJv2GGRjRUPHFxVDMkRWJTGI0+QG8MoPMneOuolfOi7oSfrJ8/BrW3SlOOFgd73pvplZ4op/EwPCNKPgsig8oh24KOPxOD3C4hOPVr5OK7TVhG0KuHGeOkUgbtdC7RBcmwXWCKbmZ6xfrxXwvtuagWp5/6d3Cu96K2Q3dhVbh/DSaJH1uMKnEW0fsuB8xXj/YI5GrpaLIFNBpIibMiwOh3EJQQCawldKBJFRN3WQ== elicb@elicb-xps-wsl"
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAnDfz+63L2/HxDvEFBWmk9+0p09fB3aIW9FtH8k99HX franco@nethermind.io" 
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHlesQZ1Z4xARl7yN72VgZTa4KDpNfyxfPMnEvF01F2K"  # Sam Fan

        # Flashbots Employee Keys
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGLiZbJ4OvpkXhw7WrKpZbB8CRaZF4WiTpPoljHcexy1" # Igor 
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIK3Od6tYI09lcB2IPFft31NrpzskA4lLIcVE6rZrzXbl"  # Nico
      ];
      hashedPassword = "!";
      shell = pkgs.bash;
    };
  };

  # === SSH CONFIGURATION ===
  services.openssh = {
    enable = true;
    settings = {
      PasswordAuthentication = false;
      KbdInteractiveAuthentication = false;
      PermitRootLogin = "prohibit-password";
      X11Forwarding = false;
      AllowTcpForwarding = false;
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
  boot.loader = {
    systemd-boot.enable = true;
    efi.canTouchEfiVariables = true;
  };

  # === HARDWARE ===
  hardware.cpu.intel.updateMicrocode = true;
}
