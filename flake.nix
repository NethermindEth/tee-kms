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
    flake-utils.lib.eachDefaultSystem (system:
      let
        overlays = [ (import rust-overlay) ];
        pkgs = import nixpkgs {
          inherit system overlays;
        };

        # Rust toolchain from rust-toolchain.toml
        rustToolchain = pkgs.rust-bin.selectLatestNightlyWith (toolchain: toolchain.default.override {
          extensions = [ "rust-src" "rustfmt" "clippy" "rust-analyzer" ];
        });

        # Build inputs for Rust projects
        nativeBuildInputs = with pkgs; [
          rustToolchain
          pkg-config
        ];

        buildInputs = with pkgs; [
          openssl
          openssl.dev
        ];

      in
      {
        devShells.default = pkgs.mkShell {
          inherit buildInputs nativeBuildInputs;

          packages = with pkgs; [
            rust-analyzer
            uv
            nixos-anywhere
            diffoscopeMinimal
            # full diffoscope requires 1GB of disk for all the deps...
            nix-diff
          ];

          # Environment variables
          OPENSSL_DIR = "${pkgs.openssl.dev}";
          OPENSSL_LIB_DIR = "${pkgs.openssl.out}/lib";
          OPENSSL_INCLUDE_DIR = "${pkgs.openssl.dev}/include";
          PKG_CONFIG_PATH = "${pkgs.openssl.dev}/lib/pkgconfig";

          # Rust-specific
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

        # Optional: packages for CI/CD
        packages.default = pkgs.stdenv.mkDerivation {
          name = "tee-guardian";
          src = ./.;
          inherit nativeBuildInputs buildInputs;
        };
      }
    );
}
