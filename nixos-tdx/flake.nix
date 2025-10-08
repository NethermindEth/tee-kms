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
        qemu-tdx = pkgs.callPackage ./qemu-tdx.nix {};
        tdx-qgs = pkgs.callPackage ./tdx-qgs.nix {};
      };

      nixosConfigurations = {
        # Production configuration (ultra-minimal TDX)
        tdx-server = nixpkgs.lib.nixosSystem {
          inherit system;
          specialArgs = {
            qemu-tdx = self.packages.${system}.qemu-tdx;
          };
          modules = [
            disko.nixosModules.disko 
            ./production.nix 
            ./disk-config.nix 
            ./hardware-configuration.nix
          ];
        };

        # Development configuration (standard kernel + TDX modules)
        tdx-development = nixpkgs.lib.nixosSystem {
          inherit system;
          specialArgs = {
            qemu-tdx = self.packages.${system}.qemu-tdx;
            tdx-qgs = self.packages.${system}.tdx-qgs;
          };
          modules = [ 
            disko.nixosModules.disko 
            ./development.nix 
            ./disk-config.nix 
            ./hardware-configuration.nix
          ];
        };

        bootstrap = nixpkgs.lib.nixosSystem {
          inherit system;
          modules = [ 
            disko.nixosModules.disko 
            ./bootstrap.nix 
            ./disk-config.nix
            ./hardware-configuration.nix
          ];
        };
      };
    };
}
