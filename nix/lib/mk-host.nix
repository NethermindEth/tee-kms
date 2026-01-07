# Host Configuration Factory
#
# Creates NixOS configurations with common infrastructure (disko, sops-nix, overlay)
# pre-configured. Supports both bootstrap and full deployment modes.
#
# Usage:
#   mkHost = import ./nix/lib/mk-host.nix { inherit nixpkgs system disko sops-nix self; };
#   nixosConfigurations.my-host = mkHost "my-host" { };
#   nixosConfigurations.my-host-bootstrap = mkHost "my-host" { bootstrap = true; };

{ nixpkgs, system, disko, sops-nix, self }:

hostName: {
  # Bootstrap mode uses standard kernel (for kexec installation)
  bootstrap ? false,
  # Kexec installer mode for netboot
  kexecInstaller ? false,
  # Additional modules to include
  extraModules ? [],
  ...
}:

let
  hostFile = ../hosts/${hostName}.nix;
in
nixpkgs.lib.nixosSystem {
  inherit system;

  # Pass through to host modules
  specialArgs = {
    inherit nixpkgs system disko sops-nix self bootstrap kexecInstaller;
  };

  modules = [
    # Apply overlay to make CC packages available in pkgs
    {
      nixpkgs.overlays = [ self.overlays.default ];
      nixpkgs.config.allowUnfree = true;
    }

    # Core infrastructure modules
    disko.nixosModules.disko
    sops-nix.nixosModules.sops

    # Host-specific configuration
    hostFile
  ]
  # Bootstrap override for initial installation
  ++ nixpkgs.lib.optionals bootstrap [
    ../bootstrap-override.nix
  ]
  # Additional modules passed by caller
  ++ extraModules;
}
