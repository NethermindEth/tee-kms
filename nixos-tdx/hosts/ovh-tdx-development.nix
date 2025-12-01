{ nixpkgs, system, disko, sops-nix, self, bootstrap ? false }:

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
    
    sops-nix.nixosModules.sops
    disko.nixosModules.disko
    ../development.nix
    ../hardware-configs/ovh-hgr-hcl-i.nix
    
    ({ config, lib, ... }: {
      config.networking.hostName = "ovh-tdx-development";

      config.host = {
        bootDrives = {
          primary = {
            id = "nvme-SAMSUNG_MZQL2960HCJR-00A07_S64FNN0XA20609";
            pciAddress = "0000:be:00.0";
          };
          mirror = {
            id = "nvme-SAMSUNG_MZQL2960HCJR-00A07_S64FNN0XA20613";
            pciAddress = "0000:bf:00.0";
          };
        };

        passthroughDrives = [
          { id = "nvme-SAMSUNG_MZQL23T8HCLS-00A07_S64HNE0RA05567"; pciAddress = "0000:3d:00.0"; }
          { id = "nvme-SAMSUNG_MZQL23T8HCLS-00A07_S64HNE0R901239"; pciAddress = "0000:3e:00.0"; }
          { id = "nvme-SAMSUNG_MZQL23T8HCLS-00A07_S64HNJ0X824437"; pciAddress = "0000:3f:00.0"; }
          { id = "nvme-SAMSUNG_MZQL23T8HCLS-00A07_S64HNN0X217735"; pciAddress = "0000:40:00.0"; }
          # Host Drives
          # { id = "nvme-SAMSUNG_MZQL23T8HCLS-00A07_S64HNN0W311280"; pciAddress = "0000:50:00.0"; }
          # { id = "nvme-SAMSUNG_MZQL23T8HCLS-00A07_S64HNN0W311279"; pciAddress = "0000:51:00.0"; }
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
  ] ++ nixpkgs.lib.optionals bootstrap [ ../bootstrap-override.nix ];
}
