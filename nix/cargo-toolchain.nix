{ pkgs ? import <nixpkgs> {} }:

pkgs.stdenv.mkDerivation rec {
    pname = "cargo-runtime";
    version = "1.0.0";
    
    # No source needed - we'll copy test binaries from host
    src = ./.;
    
    nativeBuildInputs = [ pkgs.e2fsprogs pkgs.patchelf pkgs.glibc pkgs.gcc.cc.lib pkgs.zlib ];
    phases = [ "installPhase" "packagePhase" ];
    
    installPhase = ''
      mkdir -p runtime/bin runtime/lib runtime/lib64 runtime/tests
      
      echo "📦 Adding minimal runtime libraries..."
      
      # Copy glibc dynamic linker and core libraries
      cp ${pkgs.glibc}/lib/ld-linux-x86-64.so.2 runtime/lib64/
      cp ${pkgs.glibc}/lib/libc.so.6 runtime/lib/
      cp ${pkgs.glibc}/lib/libm.so.6 runtime/lib/
      cp ${pkgs.glibc}/lib/libdl.so.2 runtime/lib/
      cp ${pkgs.glibc}/lib/libpthread.so.0 runtime/lib/
      cp ${pkgs.glibc}/lib/librt.so.1 runtime/lib/
      
      # Add libgcc_s.so.1 which is needed by Rust binaries
      cp ${pkgs.gcc.cc.lib}/lib/libgcc_s.so.1 runtime/lib/
      
      # Add zlib which may be needed by some tests
      cp ${pkgs.zlib}/lib/libz.so.1 runtime/lib/
      
      # Create test runner script
      cat > runtime/bin/run-tests << 'EOF'
#!/bin/sh
RUNTIME_ROOT="$(dirname "$(dirname "$0")")"
export LD_LIBRARY_PATH="$RUNTIME_ROOT/lib:$LD_LIBRARY_PATH"

echo "🧪 Running TDX tests with runtime libraries..."
echo "Runtime root: $RUNTIME_ROOT"
echo "Library path: $LD_LIBRARY_PATH"

# Run all test binaries in the tests directory
for test_binary in /tests/*; do
    if test -f "$test_binary" && test -x "$test_binary"; then
        echo "Running $(basename "$test_binary")..."
        "$RUNTIME_ROOT/lib64/ld-linux-x86-64.so.2" --library-path "$RUNTIME_ROOT/lib" "$test_binary" || echo "Test $(basename "$test_binary") failed"
    fi
done
EOF

      chmod +x runtime/bin/run-tests
      
      echo "✅ Runtime environment prepared"
    '';
    
    packagePhase = ''
      # Create ext4 filesystem with runtime environment
      echo "🔨 Creating runtime-only ext4 filesystem..."
      mkfs.ext4 -d runtime -F $out 524288  # 512MB instead of 1GB
      
      echo "✅ Runtime filesystem created: $(du -h $out | cut -f1)"
    '';
}
