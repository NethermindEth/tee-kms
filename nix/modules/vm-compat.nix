# VM Compatibility Module
#
# Enables `nixos-rebuild build-vm` for hosts that use sops-nix secrets.
# Disables sops and secret-dependent services in vmVariant while providing
# a test user for VM access.
#
# This module is automatically included in all hosts via mk-host.nix.

{ config, lib, ... }:

{
  virtualisation.vmVariant = {
    # Disable sops entirely for VMs (secrets can't be decrypted without host keys)
    sops.defaultSopsFile = lib.mkForce null;
    sops.secrets = lib.mkForce {};
    sops.templates = lib.mkForce {};

    # Disable services that require secrets
    guardian.development.enable = lib.mkForce false;

    # Add a test user for VM console access
    users.users.test = {
      isNormalUser = true;
      initialPassword = "test";
      extraGroups = [ "wheel" ];
    };

    # Allow passwordless sudo for test user
    security.sudo.wheelNeedsPassword = lib.mkForce false;

    # VM resources
    virtualisation = {
      memorySize = 4096;
      cores = 2;
      graphics = false;
    };
  };
}
