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
      packages.${system}.qemu-tdx = pkgs.callPackage ./qemu-tdx.nix {};

      nixosConfigurations.tdx-server = nixpkgs.lib.nixosSystem {
        inherit system;
        specialArgs = {
          qemu-tdx = self.packages.${system}.qemu-tdx;
        };
        modules = [ disko.nixosModules.disko ./configuration.nix ./disk-config.nix ];
      };
    };
}
