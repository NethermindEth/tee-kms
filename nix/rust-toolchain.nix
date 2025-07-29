{ pkgs ? import <nixpkgs> {} }:

let
  # Use stable rust from nixpkgs with musl target
  rustToolchain = pkgs.rustc.override {
    targets = [ "x86_64-unknown-linux-musl" ];
  };
  
  # Minimal cargo config for static linking
  cargoConfig = pkgs.writeText "config.toml" ''
    [build]
    target = "x86_64-unknown-linux-musl"
    
    [target.x86_64-unknown-linux-musl]
    rustflags = ["-C", "target-feature=+crt-static"]
  '';

in pkgs.runCommand "rust-toolchain-minimal" {
  buildInputs = with pkgs; [ e2fsprogs rustc cargo ];
} ''
  echo "🔨 Creating minimal Rust toolchain filesystem..."
  
  # Create directory structure
  mkdir -p toolchain/{bin,lib,.cargo}
  cd toolchain
  
  # Install rust toolchain directly from nixpkgs
  cp -r ${pkgs.rustc}/bin/* bin/
  cp -r ${pkgs.cargo}/bin/cargo bin/
  
  # Setup cargo config
  cp ${cargoConfig} .cargo/config.toml
  
  # Set up environment for verification
  export PATH="$PWD/bin:$PATH"
  export CARGO_HOME="$PWD/.cargo"
  
  # Minimal verification
  echo "🔍 Verifying toolchain..."
  cargo --version || { echo "❌ cargo verification failed"; exit 1; }
  rustc --version || { echo "❌ rustc verification failed"; exit 1; }
  
  echo "✅ Toolchain verification passed"
  
  cd ..
  
  # Create ext4 filesystem
  echo "🔨 Creating ext4 filesystem..."
  mkfs.ext4 -d toolchain -F $out 65536
  
  echo "✅ Rust toolchain filesystem created: $(du -h $out | cut -f1)"
''
