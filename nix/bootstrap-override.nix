{ config, pkgs, lib, ... }:

{
  boot.kernelPackages = lib.mkForce pkgs.linuxPackages;
  
  boot.kernelParams = lib.mkForce [
    "console=ttyS0"
    "intel_iommu=on"
    "iommu=pt"
  ];
  
  security.lockKernelModules = lib.mkForce false;
  security.protectKernelImage = lib.mkForce false;
  
  networking.firewall.enable = lib.mkForce false;
  
  systemd.services.vfio-nvme-unbind.enable = lib.mkForce false;
}
