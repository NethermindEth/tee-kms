{
  description = "TEE Guardian - Deterministic TDX Guest VM Builds";

  inputs = {
    # Pin nixpkgs to NixOS 25.11 release
    nixpkgs.url = "github:NixOS/nixpkgs/d355f89e0014e51c9511298089d7ab55fd6f7056";
  };

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};

      # Import version builds
      v0-1-0-tdx = import ./v0.1.0-tdx.nix { inherit pkgs; };
      test-vm = import ./test-vm.nix { inherit pkgs; };
    in
    {
      # Hierarchical build jobs organized by version
      hydraJobs = {
        v0-1-0-tdx = {
          inherit (v0-1-0-tdx) guardianKernel initramfs teeGuardian system;
        };

        test-vm = {
          inherit (test-vm) kernel initfs firmware boot-image tools-image all;
        };
      };
    };
}
