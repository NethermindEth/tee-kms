{
  description = "NixOS TDX Server Configuration";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-25.05";
    disko = {
      url = "github:nix-community/disko";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    sops-nix = {
      url = "github:Mic92/sops-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = { self, nixpkgs, disko, sops-nix, ... }:
    let
      system = "x86_64-linux";
      
      # Helper to create NixOS configurations with common args
      mkHost = host: extraArgs: import ./hosts/${host}.nix 
        ({ inherit nixpkgs system disko sops-nix self; } // extraArgs);

    in {
      # Overlay: Auto-inject dependencies between packages
      overlays.default = final: prev:
        let
          # Import all SGX packages from consolidated definition
          sgxPackages = final.callPackage ./packages/sgx { };
        in {
          # Intel SGX/TDX packages (auto-discovered from packages/sgx/default.nix)
          inherit (sgxPackages)
            sgxDebianRepo libsgx-enclave-common libsgx-urts
            libsgx-qe3-logic libsgx-pce-logic libsgx-tdx-logic
            libsgx-dcap-ql libsgx-dcap-default-qpl sgx-enclaves
            tdx-qgs tdx-qgs-daemon sgx-dcap-pccs
            libsgx-ra-uefi libsgx-ra-network sgx-ra-service
            sgx-pck-id-retrieval-tool;
          
          # Other TDX packages
          qemu-tdx = prev.callPackage ./packages/qemu-tdx.nix { };
          trustauthority-cli = prev.callPackage ./packages/trustauthority-cli.nix { };
        };

      # Expose packages (sourced from overlay-enabled pkgs)
      packages.${system} = 
        let 
          pkgs = import nixpkgs {
            inherit system;
            config.allowUnfree = true;
            overlays = [ self.overlays.default ];
          };
        in {
          inherit (pkgs)
            sgxDebianRepo libsgx-enclave-common libsgx-urts
            libsgx-qe3-logic libsgx-pce-logic libsgx-tdx-logic
            libsgx-dcap-ql libsgx-dcap-default-qpl sgx-enclaves
            tdx-qgs tdx-qgs-daemon sgx-dcap-pccs
            libsgx-ra-uefi libsgx-ra-network sgx-ra-service
            sgx-pck-id-retrieval-tool
            qemu-tdx trustauthority-cli;
        };

      # NixOS configurations
      nixosConfigurations = {
        ovh-tdx-development = mkHost "ovh-tdx-development" { };
        ovh-tdx-development-bootstrap = mkHost "ovh-tdx-development" { bootstrap = true; };
        open-metal-tdx-dev = mkHost "open-metal-tdx-dev" { };
        open-metal-tdx-dev-bootstrap = mkHost "open-metal-tdx-dev" { bootstrap = true; };
        open-metal-tdx-dev-kexec = mkHost "open-metal-tdx-dev" { bootstrap = true; kexecInstaller = true; };
      };
    };
}
