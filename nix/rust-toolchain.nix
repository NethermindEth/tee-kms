{ pkgs ? import <nixpkgs> {} }:

let
  # Simple test program
  simpleTest = pkgs.writeText "simple.rs" ''
    fn main() {
      println!("✅ Rust toolchain works");
    }
  '';

in pkgs.runCommand "rust-toolchain.img" {
  buildInputs = with pkgs; [ 
    genext2fs
    e2fsprogs
    gcc
    glibc
  ];
} ''
  echo "🔨 Building simplified Rust toolchain..."
  
  # Create directory structure
  mkdir -p toolchain/{bin,lib/rustlib,lib64,test}
  
  echo "🦀 Installing Rust toolchain..."
  # Core Rust tools
  cp -rL ${pkgs.rustc}/bin/* toolchain/bin/ 2>/dev/null || true
  cp -rL ${pkgs.cargo}/bin/* toolchain/bin/ 2>/dev/null || true
  
  # Install Rust standard library
  cp -rL ${pkgs.rustc}/lib/rustlib/* toolchain/lib/rustlib/ 2>/dev/null || true
  
  # Essential dynamic libraries
  cp -rL ${pkgs.glibc}/lib/* toolchain/lib/
  cp -rL ${pkgs.gcc.cc.lib}/lib/* toolchain/lib/
  
  # Create lib64 symlinks for 64-bit compatibility
  ln -sf ../lib/ld-linux-x86-64.so.2 toolchain/lib64/ld-linux-x86-64.so.2
  
  # Add test program
  cp ${simpleTest} toolchain/test/simple.rs
  
  echo "🔍 Minimal verification..."
  # Set up environment
  export PATH="$(pwd)/toolchain/bin:$PATH"
  export LD_LIBRARY_PATH="$(pwd)/toolchain/lib:$(pwd)/toolchain/lib64:$LD_LIBRARY_PATH"
  
  # Test tool versions
  toolchain/bin/rustc --version || { echo "❌ rustc failed"; exit 1; }
  toolchain/bin/cargo --version || { echo "❌ cargo failed"; exit 1; }
  
  # Test simple compilation
  cd toolchain/test
  ../bin/rustc simple.rs -o simple_test || { echo "❌ compilation failed"; exit 1; }
  ./simple_test || { echo "❌ execution failed"; exit 1; }
  cd ../..
  
  echo "✅ Core functionality verified"
  
  echo "🔨 Creating Rust toolchain filesystem image..."
  # Create ext4 filesystem directly from directory
  genext2fs -d toolchain -b 153600 -i 38456 $out
  
  # Convert to ext4
  tune2fs -O extents,uninit_bg,dir_index -j $out 2>/dev/null || true
  
  echo "✅ Rust toolchain filesystem image created: $(du -h $out | cut -f1)"
''