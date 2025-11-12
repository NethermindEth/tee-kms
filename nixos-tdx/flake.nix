{
  description = "NixOS TDX Server Configuration";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-25.05";
    
    # Disko for disk management
    disko = {
      url = "github:nix-community/disko";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = { self, nixpkgs, disko, ... }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      
    in
    {
      packages.${system} = {
        qemu-tdx = pkgs.callPackage ./services/qemu-tdx.nix {};
        tdx-qgs = pkgs.callPackage ./services/tdx-qgs.nix {};
      };

      nixosConfigurations = {
        ovh-tdx-development = import ./hosts/ovh-tdx-development.nix { inherit nixpkgs system disko self; bootstrap = false;};
        ovh-tdx-development-bootstrap = import ./hosts/ovh-tdx-development.nix {inherit nixpkgs system disko self; bootstrap = true;};
        open-metal-tdx-dev = import ./hosts/open-metal-tdx-dev.nix { inherit nixpkgs system disko self; bootstrap = false;};
        open-metal-tdx-dev-bootstrap = import ./hosts/open-metal-tdx-dev.nix {inherit nixpkgs system disko self; bootstrap = true;};
        
        # Kexec installer with OpenMetal networking for nixos-anywhere
        open-metal-kexec-installer = nixpkgs.lib.nixosSystem {
          inherit system;
          modules = [
            ./kexec-network-config.nix
            "${nixpkgs}/nixos/modules/installer/netboot/netboot-minimal.nix"
          ];
        };
      };
    };
}
