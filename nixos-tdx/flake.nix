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
      # Packages reference each other through overlay scope (final.*)
      overlays.default = final: prev: {
        # Intel SGX/TDX packages
        sgxDebianRepo = prev.callPackage ./packages/sgx/sgx-debian-local-repo.nix { };
        libsgx-enclave-common = prev.callPackage ./packages/sgx/libsgx-enclave-common.nix { };
        libsgx-urts = prev.callPackage ./packages/sgx/libsgx-urts.nix { };
        libsgx-qe3-logic = prev.callPackage ./packages/sgx/libsgx-qe3-logic.nix { };
        libsgx-pce-logic = prev.callPackage ./packages/sgx/libsgx-pce-logic.nix { };
        libsgx-tdx-logic = prev.callPackage ./packages/sgx/libsgx-tdx-logic.nix { };
        libsgx-dcap-ql = prev.callPackage ./packages/sgx/libsgx-dcap-ql.nix { };
        libsgx-dcap-default-qpl = prev.callPackage ./packages/sgx/libsgx-dcap-default-qpl.nix { };
        sgx-enclaves = prev.callPackage ./packages/sgx/sgx-enclaves.nix { };
        tdx-qgs = prev.callPackage ./packages/sgx/tdx-qgs.nix { };
        tdx-qgs-daemon = prev.callPackage ./packages/sgx/tdx-qgs-daemon.nix { };
        sgx-dcap-pccs = prev.callPackage ./packages/sgx/sgx-dcap-pccs { };
        
        # MPA Registration packages
        libsgx-ra-uefi = prev.callPackage ./packages/sgx/libsgx-ra-uefi.nix { };
        libsgx-ra-network = prev.callPackage ./packages/sgx/libsgx-ra-network.nix { };
        sgx-ra-service = prev.callPackage ./packages/sgx/sgx-ra-service.nix { };
        sgx-pck-id-retrieval-tool = prev.callPackage ./packages/sgx/sgx-pck-id-retrieval-tool.nix { };
        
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
