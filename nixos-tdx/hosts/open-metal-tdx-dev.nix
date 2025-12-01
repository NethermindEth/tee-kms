{ nixpkgs, system, disko, self, bootstrap ? false, kexecInstaller ? false }:

nixpkgs.lib.nixosSystem {
  inherit system;
  
  specialArgs = {
    qemu-tdx = self.packages.${system}.qemu-tdx;
    tdx-qgs = self.packages.${system}.tdx-qgs;
  };
  
  modules = [
    # Apply overlay to make our SGX/TDX packages available in pkgs
    {
      nixpkgs.overlays = [ self.overlays.default ];
      nixpkgs.config.allowUnfree = true;
    }
    
    disko.nixosModules.disko
    ../development.nix
  ] ++ nixpkgs.lib.optionals (!kexecInstaller) [
    ../hardware-configs/open-metal-xl-v4.nix
  ] ++ [
    
    ({ config, lib, ... }: {
      # === HOST-SPECIFIC NETWORKING CONFIGURATION ===
      config.networking = {
        hostName = "open-metal-tdx-dev";
        
        # DNS servers
        nameservers = [ "8.8.8.8" "1.1.1.1" ];
        
        # Bond configuration - LACP bonding
        bonds.bond0 = {
          driverOptions = {
            mode = "802.3ad";
            miimon = "100";
            xmit_hash_policy = "layer3+4";
          };
          interfaces = [ "ens7f0np0" "ens7f1np1" ];
        };
        
        # VLAN configuration
        vlans = {
          "bond0.8"   = { id = 8;   interface = "bond0"; };
          "bond0.250" = { id = 250; interface = "bond0"; };
          "bond0.251" = { id = 251; interface = "bond0"; };
          "bond0.252" = { id = 252; interface = "bond0"; };
          "bond0.253" = { id = 253; interface = "bond0"; };
          "bond0.254" = { id = 254; interface = "bond0"; };
        };
        
        # Interface configuration
        interfaces = {
          # Physical interfaces - MTU for jumbo frames
          ens7f0np0.mtu = 9000;
          ens7f1np1.mtu = 9000;
          
          # Bond interface
          bond0.mtu = 9000;
          
          # VLAN 8 - Customer API (DHCP)
          "bond0.8" = {
            useDHCP = true;
            mtu = 1500;
          };
          
          # VLAN 250 - Public/Inventory network
          "bond0.250" = {
            mtu = 1500;
            ipv4.addresses = [{
              address = "173.231.232.149";
              prefixLength = 28;
            }];
          };
          
          # VLAN 251 - Compute network
          "bond0.251" = {
            mtu = 9000;
            ipv4.addresses = [{
              address = "192.168.2.4";
              prefixLength = 24;
            }];
          };
          
          # VLAN 252 - Control network
          "bond0.252" = {
            mtu = 1500;
            ipv4.addresses = [{
              address = "192.168.3.4";
              prefixLength = 24;
            }];
          };
          
          # VLAN 253 - Storage network
          "bond0.253" = {
            mtu = 9000;
            ipv4.addresses = [{
              address = "192.168.4.4";
              prefixLength = 24;
            }];
          };
          
          # VLAN 254 - Tunnel network
          "bond0.254" = {
            mtu = 9000;
            ipv4.addresses = [{
              address = "192.168.5.4";
              prefixLength = 24;
            }];
          };
        };
        
        # Default gateway via VLAN 250
        defaultGateway = {
          address = "173.231.232.146";
          interface = "bond0.250";
        };
      };
      
      # CRITICAL: MAC-based interface naming for predictable network setup
      config.systemd.network.links = {
        "10-ens7f0np0" = {
          matchConfig.MACAddress = "90:5a:08:0b:c8:32";
          linkConfig.Name = "ens7f0np0";
        };
        "10-ens7f1np1" = {
          matchConfig.MACAddress = "90:5a:08:0b:c8:33";
          linkConfig.Name = "ens7f1np1";
        };
      };

      config.host = {
        bootDrives = {
          primary = {
            id = "nvme-Micron_7450_MTFDKBA960TFR_24374B1B65F5";
            pciAddress = "0000:5a:00.0";
          };
          mirror = {
            id = "nvme-Micron_7450_MTFDKBA960TFR_24374B1B65E5";
            pciAddress = "0000:5b:00.0";
          };
        };

        passthroughDrives = [
          { id = "nvme-MTFDKCC6T4TGQ-1BK1JABYY_4024105E3C19"; pciAddress = "0000:49:00.0"; }
          { id = "nvme-MTFDKCC6T4TGQ-1BK1JABYY_4024105E3D27"; pciAddress = "0000:4a:00.0"; }
          { id = "nvme-MTFDKCC6T4TGQ-1BK1JABYY_4024105E3C2A"; pciAddress = "0000:4b:00.0"; }
          { id = "nvme-MTFDKCC6T4TGQ-1BK1JABYY_4024105E3D73"; pciAddress = "0000:4c:00.0"; }
        ];

        extraAuthorizedKeys = [
          # Nethermind Engineer Keys
          "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAACAQDgDA8a/EFrgf2Vzr7+Qnh1UBzu/l5xX1e/vMtNs1hiwdPCfjv/MisPidTlvU5X1tUvAGUZodX871FdnNX1EfRbWxX2kvURaM0GPJRhzCI+vmohH365qix4/HDUCVCFMGwDV8J6n3SgOYoOfGTOaFt+Q1Xmw8hHQfGOdxrh2AYWsGEjOhen4lPhZVDKzUB6+ZQmFnDWS9nd7ds8YOJ6ryxgdEICaD+rPSCDaRDJy5iHM4hyNITTm50pCR+oeYZ1Ay8q5ec3XEmpFGQSw4Roz5LV95TIfb0U7In8TTPGFrIPkxsvrEhBIdAVTcJXctHC4Ei2kOCAz0ArM0qA/L/Lpu7BNb/7eNHICEekTGx7v2tPqiE8+zTU8r7P2f5jWLcVYcJX8Xmj9xzBccR8Jo21+oujwo9Z2Yae94cdDkQeSQpASi/lZo7u7X7dfmUU70pypaDJhNwJv2GGRjRUPHFxVDMkRWJTGI0+QG8MoPMneOuolfOi7oSfrJ8/BrW3SlOOFgd73pvplZ4op/EwPCNKPgsig8oh24KOPxOD3C4hOPVr5OK7TVhG0KuHGeOkUgbtdC7RBcmwXWCKbmZ6xfrxXwvtuagWp5/6d3Cu96K2Q3dhVbh/DSaJH1uMKnEW0fsuB8xXj/YI5GrpaLIFNBpIibMiwOh3EJQQCawldKBJFRN3WQ== elicb@elicb-xps-wsl"
          "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAnDfz+63L2/HxDvEFBWmk9+0p09fB3aIW9FtH8k99HX franco@nethermind.io" 
          "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHlesQZ1Z4xARl7yN72VgZTa4KDpNfyxfPMnEvF01F2K" # Sam Fan

          # Flashbots Engineer Keys
          "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGLiZbJ4OvpkXhw7WrKpZbB8CRaZF4WiTpPoljHcexy1"  # Igor
          "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIK3Od6tYI09lcB2IPFft31NrpzskA4lLIcVE6rZrzXbl" # Nico
        ];
      };
    })
  ] ++ nixpkgs.lib.optionals bootstrap [ 
    ../bootstrap-override.nix 
  ] ++ nixpkgs.lib.optionals kexecInstaller [
    ({ modulesPath, ... }: {
      imports = [ (modulesPath + "/installer/netboot/netboot-minimal.nix") ];
      disko.devices = nixpkgs.lib.mkForce {};
    })
  ];
}
