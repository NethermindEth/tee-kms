{ nixpkgs, system, disko, self, bootstrap ? false }:

nixpkgs.lib.nixosSystem {
  inherit system;
  
  specialArgs = {
    qemu-tdx = self.packages.${system}.qemu-tdx;
    tdx-qgs = self.packages.${system}.tdx-qgs;
  };
  
  modules = [
    disko.nixosModules.disko
    ../development.nix
    ../hardware-configs/open-metal-xl-v4.nix
    
    ({ config, lib, ... }: {
      config.networking.hostName = "open-metal-tdx-dev";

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
  ] ++ nixpkgs.lib.optionals bootstrap [ ../bootstrap-override.nix ];
}
