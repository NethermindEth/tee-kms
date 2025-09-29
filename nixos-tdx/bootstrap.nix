
{ config, pkgs, lib, ... }:
{
  imports = [
    ./common.nix      # includes all SSH Keys
    ./disk-config.nix # disk-layout
  ];

  # Standard kernel (kexec-enabled)
  boot.kernelPackages = pkgs.linuxPackages;

  # Basic system
  networking.hostName = "nixos-bootstrap";
  networking.firewall.enable = false;
  system.stateVersion = "25.05";

  # Enable flakes
  nix.settings.experimental-features = [ "nix-command" "flakes" ];
}
