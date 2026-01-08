# Host Configuration Factory
#
# Creates NixOS configurations with common infrastructure (disko, sops-nix, overlay)
# pre-configured.
#
# Usage:
#   mkHost = import ./nix/lib/mk-host.nix { inherit nixpkgs system disko sops-nix self; };
#   nixosConfigurations.my-host = mkHost "my-host" { };
#   nixosConfigurations.my-host-kexec = mkHost "my-host" { kexecInstaller = true; };

{ nixpkgs, system, disko, sops-nix, self }:

hostName: {
  # Kexec installer mode - builds a kexec tarball for nixos-anywhere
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
    inherit nixpkgs system disko sops-nix self kexecInstaller;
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

    # VM compatibility (enables build-vm with sops-nix)
    ../../nix/modules/vm-compat.nix

    # Host-specific configuration
    hostFile
  ]
  # Additional modules passed by caller
  ++ extraModules;
}
