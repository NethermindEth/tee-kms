{ pkgs ? import <nixpkgs> {} }:

pkgs.stdenv.mkDerivation rec {
    pname = "rust-standalone";
    version = "1.88.0";
    
    src = pkgs.fetchurl {
      url = "https://static.rust-lang.org/dist/rust-${version}-x86_64-unknown-linux-gnu.tar.xz";
      sha256 = "sha256-e1Q3wdGKF0+q4lOhjqwiwyKI3M/An/eNXumbdGfiG8o="; 
    };
    
    nativeBuildInputs = [ pkgs.e2fsprogs pkgs.glibc pkgs.patchelf pkgs.gcc.cc.lib pkgs.zlib pkgs.bash ];
    phases = [ "unpackPhase" "installPhase" "verifyPhase" "packagePhase" ];
    
    installPhase = ''
      mkdir -p toolchain
      
      ${pkgs.bash}/bin/bash install.sh --prefix=toolchain --components=rustc,rust-std-x86_64-unknown-linux-gnu,cargo
      
      # Add glibc and required libraries for self-containment
      echo "📦 Adding glibc and required libraries for toolchain self-containment..."
      mkdir -p toolchain/lib toolchain/lib64
      
      # Copy glibc dynamic linker and core libraries
      cp ${pkgs.glibc}/lib/ld-linux-x86-64.so.2 toolchain/lib64/
      cp ${pkgs.glibc}/lib/libc.so.6 toolchain/lib/
      cp ${pkgs.glibc}/lib/libm.so.6 toolchain/lib/
      cp ${pkgs.glibc}/lib/libdl.so.2 toolchain/lib/
      cp ${pkgs.glibc}/lib/libpthread.so.0 toolchain/lib/
      cp ${pkgs.glibc}/lib/librt.so.1 toolchain/lib/
      
      # Add libgcc_s.so.1 which is needed by Rust
      cp ${pkgs.gcc.cc.lib}/lib/libgcc_s.so.1 toolchain/lib/
      
      # Add zlib which is needed by Rust
      cp ${pkgs.zlib}/lib/libz.so.1 toolchain/lib/
      
      # Patch all Rust binaries to use our bundled glibc
      echo "🔧 Patching Rust binaries to use bundled glibc..."
      for binary in toolchain/bin/*; do
        if [[ -f "$binary" && -x "$binary" ]]; then
          echo "  Patching $(basename $binary)..."
          patchelf --set-interpreter "$PWD/toolchain/lib64/ld-linux-x86-64.so.2" "$binary" 2>/dev/null || true
        fi
      done
      
      # Rename original binaries and create wrappers
      echo "📝 Creating wrapper scripts for cargo and rustc..."
      mv toolchain/bin/cargo toolchain/bin/cargo.orig
      mv toolchain/bin/rustc toolchain/bin/rustc.orig
      
      cat > toolchain/bin/cargo << 'EOF'
#!/bin/sh
TOOLCHAIN_ROOT="$(dirname "$(dirname "$0")")"
exec "$TOOLCHAIN_ROOT/lib64/ld-linux-x86-64.so.2" --library-path "$TOOLCHAIN_ROOT/lib" "$TOOLCHAIN_ROOT/bin/cargo.orig" "$@"
EOF

      cat > toolchain/bin/rustc << 'EOF'
#!/bin/sh
TOOLCHAIN_ROOT="$(dirname "$(dirname "$0")")"
exec "$TOOLCHAIN_ROOT/lib64/ld-linux-x86-64.so.2" --library-path "$TOOLCHAIN_ROOT/lib" "$TOOLCHAIN_ROOT/bin/rustc.orig" "$@"
EOF

      chmod +x "toolchain/bin/cargo" "toolchain/bin/rustc"
    '';

    verifyPhase = ''
      echo "🔍 Verifying toolchain..."
      
      toolchain/bin/cargo --version || { echo "❌ cargo verification failed"; exit 1; }
      toolchain/bin/rustc --version || { echo "❌ rustc verification failed"; exit 1; }
      
      echo "✅ Toolchain verified with bundled glibc"  
    '';
    
    packagePhase = ''
      
      # Create ext4 filesystem with self-contained toolchain
      echo "🔨 Creating self-contained ext4 filesystem..."
      mkfs.ext4 -d toolchain -F $out 1048576

      echo "✅ Self-contained Rust toolchain filesystem created: $(du -h $out | cut -f1)"
    '';
  }
