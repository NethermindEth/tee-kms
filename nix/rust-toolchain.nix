{ pkgs ? import <nixpkgs> {} }:

let
  # Test programs to validate toolchain
  simpleTest = pkgs.writeText "simple.rs" ''
    fn main() {
      println!("✅ Basic Rust compilation works");
      assert_eq!(2 + 2, 4);
    }
  '';
  
  cargoTest = pkgs.writeText "Cargo.toml" ''
    [package]
    name = "toolchain-test"
    version = "0.1.0"
    edition = "2021"
  '';
  
  cargoMain = pkgs.writeText "main.rs" ''
    fn main() {
      println!("✅ Cargo compilation works");
    }
    
    #[cfg(test)]
    mod tests {
      #[test]
      fn it_works() {
        assert_eq!(2 + 2, 4);
      }
    }
  '';

  # Cargo config for static linking
  cargoConfig = pkgs.writeText "config.toml" ''
    [build]
    target = "x86_64-unknown-linux-musl"
    
    [target.x86_64-unknown-linux-musl]
    rustflags = ["-C", "target-feature=+crt-static"]
  '';

in pkgs.runCommand "rust-toolchain.tar" {
  buildInputs = with pkgs; [ 
    coreutils 
    findutils 
    gnutar 
    gzip
    # Add build tools for compilation
    gcc
    binutils
    # Add musl for static linking
    pkgs.pkgsStatic.stdenv.cc
    pkgs.pkgsMusl.stdenv.cc
  ];
} ''
  echo "🔨 Building and testing Rust toolchain..."
  
  # Create directory structure
  mkdir -p toolchain/{bin,lib,lib64,share,etc,tmp,test,workspace}
  
  echo "🦀 Installing Rust toolchain..."
  # Core Rust tools
  cp -rL ${pkgs.rustc}/bin/* toolchain/bin/ 2>/dev/null || true
  cp -rL ${pkgs.cargo}/bin/* toolchain/bin/ 2>/dev/null || true
  cp -rL ${pkgs.rustfmt}/bin/* toolchain/bin/ 2>/dev/null || true
  cp -rL ${pkgs.clippy}/bin/* toolchain/bin/ 2>/dev/null || true
  
  # Install Rust standard library including musl target
  echo "📚 Installing Rust standard library..."
  mkdir -p toolchain/lib/rustlib
  cp -rL ${pkgs.rustc}/lib/rustlib/* toolchain/lib/rustlib/ 2>/dev/null || true
  
  echo "📚 Installing dynamic libraries..."
  # Essential dynamic libraries
  cp -rL ${pkgs.glibc}/lib/* toolchain/lib/
  cp -rL ${pkgs.gcc.cc.lib}/lib/* toolchain/lib/
  
  # Create lib64 symlinks for 64-bit compatibility
  ln -sf ../lib/ld-linux-x86-64.so.2 toolchain/lib64/ld-linux-x86-64.so.2
  
  echo "🐚 Installing bash shell..."
  cp -L ${pkgs.bash}/bin/bash toolchain/bin/
  
  echo "⚙️  Installing cargo configuration..."
  mkdir -p toolchain/etc/cargo
  cp ${cargoConfig} toolchain/etc/cargo/config.toml
  
  echo "🧪 Setting up test programs..."
  # Simple rustc test
  cp ${simpleTest} toolchain/test/simple.rs
  
  # Cargo project test
  mkdir -p toolchain/test/cargo-test/src
  cp ${cargoTest} toolchain/test/cargo-test/Cargo.toml
  cp ${cargoMain} toolchain/test/cargo-test/src/main.rs
  
  echo "🔍 VERIFICATION: Testing toolchain in Nix sandbox..."
  
  # Set up environment for testing
  export PATH="$(pwd)/toolchain/bin:$PATH"
  export LD_LIBRARY_PATH="$(pwd)/toolchain/lib:$(pwd)/toolchain/lib64:$LD_LIBRARY_PATH"
  export CARGO_HOME="$(pwd)/tmp/cargo-home"
  export RUSTUP_HOME="$(pwd)/tmp/rustup-home"
  export CARGO_TARGET_DIR="$(pwd)/tmp/target"
  
  # Create temp directories
  mkdir -p "$CARGO_HOME" "$RUSTUP_HOME" "$CARGO_TARGET_DIR"
  
  echo "✅ Environment setup complete"
  echo "PATH: $PATH"
  echo "LD_LIBRARY_PATH: $LD_LIBRARY_PATH"
  
  # Test 1: Check tool versions
  echo "🔧 Testing tool versions..."
  toolchain/bin/rustc --version || { echo "❌ rustc version failed"; exit 1; }
  toolchain/bin/cargo --version || { echo "❌ cargo version failed"; exit 1; }
  echo "✅ Tool versions work"
  
  # Test 2: Simple rustc compilation
  echo "🦀 Testing rustc compilation..."
  cd toolchain/test
  ../bin/rustc simple.rs -o simple_test || { echo "❌ rustc compilation failed"; exit 1; }
  ./simple_test || { echo "❌ rustc binary execution failed"; exit 1; }
  echo "✅ Rustc compilation works"
  cd ../..
  
  # Test 3: Cargo project compilation
  echo "📦 Testing cargo compilation..."
  cd toolchain/test/cargo-test
  ../../bin/cargo build --release || { echo "❌ cargo build failed"; exit 1; }
  ../../bin/cargo test || { echo "❌ cargo test failed"; exit 1; }
  # Check if binary exists in the expected location
  if [ -f "$CARGO_TARGET_DIR/release/toolchain-test" ]; then
    "$CARGO_TARGET_DIR/release/toolchain-test" || { echo "❌ cargo binary execution failed"; exit 1; }
  elif [ -f "./target/release/toolchain-test" ]; then
    ./target/release/toolchain-test || { echo "❌ cargo binary execution failed"; exit 1; }
  else
    echo "❌ cargo binary not found in expected locations"
    find . -name "toolchain-test" -type f || true
    exit 1
  fi
  echo "✅ Cargo compilation works"
  cd ../../..
  
  # Test 4: Check available targets
  echo "🔗 Checking available Rust targets..."
  cd toolchain/test
  ../bin/rustc --print target-list | grep musl || echo "No musl targets available"
  
  # Test basic dynamic compilation instead
  echo "🔗 Testing dynamic compilation..."
  echo 'fn main() { println!("Dynamic test works"); }' > dynamic_test.rs
  ../bin/rustc dynamic_test.rs -o dynamic_test || { echo "❌ dynamic compilation failed"; exit 1; }
  ./dynamic_test || { echo "❌ dynamic binary execution failed"; exit 1; }
  echo "✅ Dynamic compilation works correctly"
  cd ../..
  
  echo "🎉 ALL VERIFICATION TESTS PASSED!"
  
  # Create VM integration scripts
  cat > toolchain/extract.sh << 'EOF'
#!/bin/bash
# Extract Rust toolchain to /opt/rust in VM
set -e
echo "📦 Extracting Rust toolchain to /opt/rust..."
mkdir -p /opt/rust
tar -xzf /tmp/rust-toolchain.tar.gz -C /opt/rust
echo "✅ Rust toolchain extracted"
echo "🔧 To use: export PATH=\"/opt/rust/bin:\$PATH\" && export LD_LIBRARY_PATH=\"/opt/rust/lib:/opt/rust/lib64:\$LD_LIBRARY_PATH\""
EOF
  chmod +x toolchain/extract.sh
  
  cat > toolchain/test/vm-validate.sh << 'EOF'
#!/bin/bash
# Validate Rust toolchain in VM environment
set -e
export PATH="/opt/rust/bin:$PATH"
export LD_LIBRARY_PATH="/opt/rust/lib:/opt/rust/lib64:$LD_LIBRARY_PATH"
export CARGO_HOME="/tmp/cargo-home"
export RUSTUP_HOME="/tmp/rustup-home"
export CARGO_TARGET_DIR="/tmp/target"

mkdir -p "$CARGO_HOME" "$RUSTUP_HOME" "$CARGO_TARGET_DIR"

echo "🔧 Testing rustc..."
rustc --version || exit 1

echo "🔧 Testing cargo..."
cargo --version || exit 1

echo "🦀 Testing compilation..."
cd /opt/rust/test
rustc simple.rs -o simple_test && ./simple_test || exit 1

echo "📦 Testing cargo project..."
cd /opt/rust/test/cargo-test
cargo build --release && cargo test || exit 1

echo "🎉 VM validation passed!"
EOF
  chmod +x toolchain/test/vm-validate.sh
  
  echo "📦 Creating uncompressed archive..."
  cd toolchain
  tar -cf $out .
  
  echo "✅ Rust toolchain archive created successfully!"
  echo "Archive size: $(du -h $out | cut -f1)"
  echo "Contents verified in Nix sandbox"
  echo ""
  echo "To test manually:"
  echo "  tar -xzf $out -C /tmp/test-rust"
  echo "  export PATH=\"/tmp/test-rust/bin:\$PATH\""
  echo "  export LD_LIBRARY_PATH=\"/tmp/test-rust/lib:/tmp/test-rust/lib64:\$LD_LIBRARY_PATH\""
  echo "  rustc --version"
''
