{
  description = "TEE Guardian - Confidential Computing Infrastructure";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-25.05";
    nixpkgs-unstable.url = "github:NixOS/nixpkgs/nixos-unstable";
    disko = {url = "github:nix-community/disko";  inputs.nixpkgs.follows = "nixpkgs";};

    sops-nix = {url = "github:Mic92/sops-nix"; inputs.nixpkgs.follows = "nixpkgs";};
    flake-utils.url = "github:numtide/flake-utils";
    rust-overlay = {url = "github:oxalica/rust-overlay"; inputs.nixpkgs.follows = "nixpkgs-unstable";};
  };

  outputs = { self, nixpkgs, nixpkgs-unstable, disko, sops-nix, flake-utils, rust-overlay }:
    let
      system = "x86_64-linux";

      # Host configuration factory
      mkHost = import ./nix/lib/mk-host.nix {
        inherit nixpkgs system disko sops-nix self;
      };

    in

      # Per-system outputs (dev shells)
    flake-utils.lib.eachDefaultSystem (system:
      let
        # Development uses unstable + rust overlay
        pkgs = import nixpkgs-unstable {
          inherit system;
          overlays = [ (import rust-overlay) ];
        };

        rustToolchain = pkgs.rust-bin.selectLatestNightlyWith (toolchain:
          toolchain.default.override {
            extensions = [ "rust-src" "rustfmt" "clippy" "rust-analyzer" ];
          }
        );

        # Intel DCAP development package (headers + stub library for bindgen)
        intel-dcap = pkgs.callPackage ./nix/packages/intel-dcap.nix { };

        nativeBuildInputs = with pkgs; [ rustToolchain pkg-config clang ];
        buildInputs = with pkgs; [ openssl openssl.dev libclang.lib intel-dcap.dev ];

      in
      {
        devShells.default = pkgs.mkShell {
          inherit buildInputs nativeBuildInputs;
          packages = with pkgs; [
            rust-analyzer
            uv
            nixos-anywhere
            diffoscopeMinimal
            nix-diff
            sshuttle
          ];

          OPENSSL_DIR = "${pkgs.openssl.dev}";
          OPENSSL_LIB_DIR = "${pkgs.openssl.out}/lib";
          OPENSSL_INCLUDE_DIR = "${pkgs.openssl.dev}/include";
          PKG_CONFIG_PATH = "${pkgs.openssl.dev}/lib/pkgconfig";
          LIBCLANG_PATH = "${pkgs.libclang.lib}/lib";
          BINDGEN_EXTRA_CLANG_ARGS = "-I${intel-dcap.dev}/include";
          LIBRARY_PATH = "${intel-dcap.dev}/lib";
          LD_LIBRARY_PATH = "${intel-dcap.dev}/lib";
          RUST_SRC_PATH = "${rustToolchain}/lib/rustlib/src/rust/library";
          RUST_BACKTRACE = "1";

          shellHook = ''
            export PATH="$PWD/.venv/bin:$PATH"
            echo "-- TEE Guardian Dev Environment ---"
            echo "  guardian test unit          - Run Rust tests in TDX guest VM"
            echo "  guardian test integration   - Run service integration tests"
            echo ""
          '';
        };
      }
    ) // {

      overlays.default = import ./nix/overlay.nix;

      packages.${system} =
        let
          pkgs = import nixpkgs {
            inherit system;
            config.allowUnfree = true;
            overlays = [ self.overlays.default ];
          };
        in
        {
          # Intel SGX/TDX packages
          inherit (pkgs)
            sgxDebianRepo
            libsgx-enclave-common
            libsgx-urts
            libsgx-qe3-logic
            libsgx-pce-logic
            libsgx-tdx-logic
            libsgx-dcap-ql
            libsgx-dcap-default-qpl
            sgx-enclaves
            tdx-qgs
            tdx-qgs-daemon
            sgx-dcap-pccs
            libsgx-ra-uefi
            libsgx-ra-network
            sgx-ra-service
            sgx-pck-id-retrieval-tool;

          # QEMU variants
          inherit (pkgs) qemu-coco qemu-tdx qemu-sev;

          # AMD SEV-SNP packages
          inherit (pkgs) snphost;

          # Other tools
          inherit (pkgs) trustauthority-cli;
        };

      nixosConfigurations = {
        # Intel TDX hosts
        ovh-tdx-development = mkHost "ovh-tdx-development" { };
        ovh-tdx-development-bootstrap = mkHost "ovh-tdx-development" { bootstrap = true; };

        open-metal-tdx-dev = mkHost "open-metal-tdx-dev" { };
        open-metal-tdx-dev-bootstrap = mkHost "open-metal-tdx-dev" { bootstrap = true; };
        open-metal-tdx-dev-kexec = mkHost "open-metal-tdx-dev" {
          bootstrap = true;
          kexecInstaller = true;
        };

        # AMD SEV-SNP hosts
        # hetzner-sev-development = mkHost "hetzner-sev-development" { };
      };

      hydraJobs = {
        v0-1-0-tdx = import ./nix/releases/v0.1.0-tdx.nix;
        test-vm = import ./nix/releases/test-vm.nix;
      };
    };
}
