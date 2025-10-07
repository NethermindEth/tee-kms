{ pkgs ? import <nixpkgs> {} }:

let
  # Essential development tools
  devTools = with pkgs; [
    rustc
    cargo
    gcc
    binutils
    glibc.dev
    pkg-config
    cmake
    gnumake
    openssl.dev
    zlib.dev
    sqlite.dev
    git
    curl
    wget
  ];

in pkgs.buildEnv {
  name = "rust-toolchain-bundle";
  
  paths = devTools;
  
  # Create activation script and utilities
  postBuild = ''
    # Create activation script
    cat > $out/activate << 'EOF'
#!/bin/bash
# Rust Toolchain Bundle Activation Script

BUNDLE_ROOT="$(cd "$(dirname "''${BASH_SOURCE[0]}")" && pwd)"

echo "🦀 Activating Rust Toolchain Bundle..."

# Set up PATH
export PATH="$BUNDLE_ROOT/bin:$PATH"

# Set up library paths
export LD_LIBRARY_PATH="$BUNDLE_ROOT/lib:$BUNDLE_ROOT/lib64:''${LD_LIBRARY_PATH:-}"

# Set up pkg-config
export PKG_CONFIG_PATH="$BUNDLE_ROOT/lib/pkgconfig:''${PKG_CONFIG_PATH:-}"

# Set up include paths
export C_INCLUDE_PATH="$BUNDLE_ROOT/include:''${C_INCLUDE_PATH:-}"
export CPLUS_INCLUDE_PATH="$BUNDLE_ROOT/include:''${CPLUS_INCLUDE_PATH:-}"

# Rust-specific environment
export CARGO_HOME="''${CARGO_HOME:-$HOME/.cargo}"
export RUSTUP_HOME="''${RUSTUP_HOME:-$HOME/.rustup}"
export RUST_BACKTRACE=1

# Create cargo config for better linking
mkdir -p "$CARGO_HOME"
if [ ! -f "$CARGO_HOME/config.toml" ]; then
    cat > "$CARGO_HOME/config.toml" << 'CARGO_EOF'
[build]
target = "x86_64-unknown-linux-gnu"

[target.x86_64-unknown-linux-gnu]
linker = "gcc"

[env]
PKG_CONFIG_ALLOW_CROSS = { value = "1", force = true }
CARGO_EOF
fi

echo "✅ Rust toolchain activated!"
echo "📍 Rust: $(rustc --version 2>/dev/null || echo 'Not found')"
echo "📍 Cargo: $(cargo --version 2>/dev/null || echo 'Not found')"
echo "📍 GCC: $(gcc --version 2>/dev/null | head -1 || echo 'Not found')"
echo
echo "Ready for development!"
EOF

    chmod +x $out/activate

    echo "✅ Rust toolchain bundle created successfully"
    echo "📊 Bundle size: $(du -sh $out | cut -f1)"
    echo "📁 Location: $out"
    echo "🚀 Ready for use or mounting"
  '';
  
  meta = with pkgs.lib; {
    description = "Complete Rust development toolchain bundle for TDX environments";
    platforms = platforms.linux;
  };
}
