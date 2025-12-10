{
  description = "TEE Guardian - TDX attestation and KMS development environment";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
    rust-overlay = {
      url = "github:oxalica/rust-overlay";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = { self, nixpkgs, flake-utils, rust-overlay }:
    let
      # Import release builds with their own pinned nixpkgs
      system = "x86_64-linux";
      releases-pkgs = import (fetchTarball {
        url = "https://github.com/NixOS/nixpkgs/archive/d355f89e0014e51c9511298089d7ab55fd6f7056.tar.gz";
        sha256 = "01nxz6adq7lbpsidak1y2nrlvi8f7ds89zfn33bwfqfy4r2gkzhr";
      }) { inherit system; };
      
      v0-1-0-tdx = import ./releases/v0.1.0-tdx.nix { pkgs = releases-pkgs; };
      test-vm = import ./releases/test-vm.nix { pkgs = releases-pkgs; };
    in
    flake-utils.lib.eachDefaultSystem (system:
      let
        overlays = [ (import rust-overlay) ];
        pkgs = import nixpkgs {
          inherit system overlays;
        };

        rustToolchain = pkgs.rust-bin.selectLatestNightlyWith (toolchain: toolchain.default.override {
          extensions = [ "rust-src" "rustfmt" "clippy" "rust-analyzer" ];
        });

        nativeBuildInputs = with pkgs; [ rustToolchain pkg-config ];
        buildInputs = with pkgs; [ openssl openssl.dev ];
      in
      {
        devShells.default = pkgs.mkShell {
          inherit buildInputs nativeBuildInputs;
          packages = with pkgs; [ rust-analyzer uv nixos-anywhere diffoscopeMinimal nix-diff ];
          OPENSSL_DIR = "${pkgs.openssl.dev}";
          OPENSSL_LIB_DIR = "${pkgs.openssl.out}/lib";
          OPENSSL_INCLUDE_DIR = "${pkgs.openssl.dev}/include";
          PKG_CONFIG_PATH = "${pkgs.openssl.dev}/lib/pkgconfig";
          RUST_SRC_PATH = "${rustToolchain}/lib/rustlib/src/rust/library";
          RUST_BACKTRACE = "1";
          shellHook = ''
            export PATH="$PWD/.venv/bin:$PATH"
            echo "TEE Guardian Development Environment"
            echo "====================================="
            echo ""
            echo "Available commands:"
            echo "  guardian test unit          - Run Rust tests in guest VM"
            echo "  guardian test integration   - Run Python integration tests"
            echo "  guardian setup              - Interactive setup wizard"
            echo "  guardian ssh                - SSH into guest VM"
            echo "  cargo test                  - Run tests locally (if not TDX-specific)"
            echo ""
          '';
        };
      }
    ) // {
      hydraJobs = {
        v0-1-0-tdx = {
          inherit (v0-1-0-tdx) guardianKernel initramfs teeGuardian system;
        };
        test-vm = {
          inherit (test-vm) kernel initfs firmware boot-image tools-image all rustWorkspace;
        };
      };
    };
}
