{
  description = "NixOS cloud-init QCOW2 image";

  inputs.nixpkgs.url = "github:nixos/nixpkgs";

  outputs = { nixpkgs, ... }: 
    let
      pkgs = nixpkgs.legacyPackages.x86_64-linux;
    in {
      packages.x86_64-linux.default = pkgs.callPackage "${nixpkgs}/nixos/lib/make-disk-image.nix" {
        config = (nixpkgs.lib.nixosSystem {
          system = "x86_64-linux";

          modules = [{
            system.stateVersion = "25.05";
            nixpkgs.hostPlatform = "x86_64-linux";
            networking.hostName = "nixos-cloudinit";
            
            fileSystems."/" = {
              label = "nixos";
              fsType = "ext4";
              autoResize = true;
            };
            boot.loader.grub.device = "/dev/nvme0";

            services.openssh.enable = true;

            services.cloud-init = {
              enable = true;
              network.enable = true;
              config = ''
                system_info:
                  distro: nixos
                  network:
                    renderers: [ 'networkd' ]
                  default_user:
                    name: ops
                users:
                    - default
                ssh_pwauth: false
                chpasswd:
                  expire: false
                cloud_init_modules:
                  - migrator
                  - seed_random
                  - growpart
                  - resizefs
                cloud_config_modules:
                  - disk_setup
                  - mounts
                  - set-passwords
                  - ssh
                cloud_final_modules: []
              '';
            };
          }];
        }).config;
        name = "nixos-cloudinit";
        format = "qcow2-compressed";
        copyChannel = false;
      };
    };
}
