{ pkgs ? import <nixpkgs> {} }:

pkgs.stdenv.mkDerivation rec {
    pname = "compiler-toolchain";
    version = "1.88.0";
    
    src = pkgs.fetchurl {
      url = "https://static.rust-lang.org/dist/rust-${version}-x86_64-unknown-linux-gnu.tar.xz";
      sha256 = "sha256-e1Q3wdGKF0+q4lOhjqwiwyKI3M/An/eNXumbdGfiG8o="; 
    };
    
    nativeBuildInputs = [ 
      pkgs.e2fsprogs pkgs.glibc pkgs.patchelf pkgs.gcc.cc.lib pkgs.zlib pkgs.bash
      # C compiler toolchain components
      pkgs.gcc.cc pkgs.binutils pkgs.glibc.dev pkgs.linuxHeaders pkgs.gnumake
    ];
    phases = [ "unpackPhase" "installPhase" "verifyPhase" "packagePhase" ];
    
    installPhase = ''
      mkdir -p toolchain
      
      # Install Rust toolchain
      echo "🦀 Installing Rust toolchain..."
      ${pkgs.bash}/bin/bash install.sh --prefix=toolchain --components=rustc,rust-std-x86_64-unknown-linux-gnu,cargo
      
      # Add glibc and required libraries for self-containment
      echo "📦 Adding glibc and required libraries for toolchain self-containment..."
      mkdir -p toolchain/lib toolchain/lib64 toolchain/include toolchain/libexec
      
      # Copy glibc dynamic linker and core libraries
      cp ${pkgs.glibc}/lib/ld-linux-x86-64.so.2 toolchain/lib64/
      cp ${pkgs.glibc}/lib/libc.so.6 toolchain/lib/
      cp ${pkgs.glibc}/lib/libm.so.6 toolchain/lib/
      cp ${pkgs.glibc}/lib/libdl.so.2 toolchain/lib/
      cp ${pkgs.glibc}/lib/libpthread.so.0 toolchain/lib/
      cp ${pkgs.glibc}/lib/librt.so.1 toolchain/lib/
      
      # Add libgcc_s.so.1 which is needed by Rust and GCC
      cp ${pkgs.gcc.cc.lib}/lib/libgcc_s.so.1 toolchain/lib/
      
      # Add zlib which is needed by Rust
      cp ${pkgs.zlib}/lib/libz.so.1 toolchain/lib/
      
      # Add C compiler components
      echo "🔧 Adding C compiler toolchain..."
      
      # Copy GCC binaries (use unwrapped version)
      cp ${pkgs.gcc.cc}/bin/gcc toolchain/bin/
      cp ${pkgs.gcc.cc}/bin/g++ toolchain/bin/
      cp ${pkgs.gcc.cc}/bin/cpp toolchain/bin/
      
      # Copy binutils
      cp ${pkgs.binutils}/bin/ld toolchain/bin/
      cp ${pkgs.binutils}/bin/ar toolchain/bin/
      cp ${pkgs.binutils}/bin/as toolchain/bin/
      cp ${pkgs.binutils}/bin/nm toolchain/bin/
      cp ${pkgs.binutils}/bin/objcopy toolchain/bin/
      cp ${pkgs.binutils}/bin/objdump toolchain/bin/
      cp ${pkgs.binutils}/bin/ranlib toolchain/bin/
      cp ${pkgs.binutils}/bin/strip toolchain/bin/
      
      # Copy make
      cp ${pkgs.gnumake}/bin/make toolchain/bin/
      
      # Copy GCC internal components (needed for compilation)
      echo "📁 Copying GCC internal components..."
      if [ -d "${pkgs.gcc.cc}/libexec/gcc" ]; then
        cp -r ${pkgs.gcc.cc}/libexec/gcc toolchain/libexec/
        # Make sure collect2 and other tools are executable
        chmod +x toolchain/libexec/gcc/x86_64-unknown-linux-gnu/14.3.0/* 2>/dev/null || true
      fi
      
      # Create the lib/gcc directory structure that GCC expects
      echo "📁 Creating GCC lib directory structure..."
      mkdir -p toolchain/lib/gcc/x86_64-unknown-linux-gnu/14.3.0
      if [ -d "${pkgs.gcc.cc}/lib/gcc/x86_64-unknown-linux-gnu/14.3.0" ]; then
        # Copy GCC version-specific files
        cp -r ${pkgs.gcc.cc}/lib/gcc/x86_64-unknown-linux-gnu/14.3.0/* toolchain/lib/gcc/x86_64-unknown-linux-gnu/14.3.0/ 2>/dev/null || true
      fi
      
      # Patch the libexec binaries to use our bundled glibc
      echo "🔧 Patching GCC libexec binaries..."
      if [ -d "toolchain/libexec/gcc/x86_64-unknown-linux-gnu/14.3.0" ]; then
        for binary in toolchain/libexec/gcc/x86_64-unknown-linux-gnu/14.3.0/*; do
          if [[ -f "$binary" && -x "$binary" ]]; then
            if file "$binary" | grep -q "ELF"; then
              echo "  Patching $(basename $binary)..."
              patchelf --set-interpreter "$PWD/toolchain/lib64/ld-linux-x86-64.so.2" "$binary" 2>/dev/null || true
            fi
          fi
        done
      fi
      
      # Copy development headers
      echo "📄 Copying development headers..."
      cp -r ${pkgs.glibc.dev}/include/* toolchain/include/
      # Make include directory writable before merging Linux headers
      chmod -R u+w toolchain/include/
      # Copy Linux headers with proper directory merging using tar
      (cd ${pkgs.linuxHeaders}/include && tar cf - .) | (cd toolchain/include && tar xf -) || true
      
      # Copy GCC built-in headers (stddef.h, etc.) - just the essential ones
      echo "📄 Copying GCC built-in headers..."
      if [ -d "${pkgs.gcc.cc}/lib/gcc" ]; then
        # Find the GCC version-specific include directory (not plugin/include)
        gcc_include_dir=$(find ${pkgs.gcc.cc}/lib/gcc -path "*/include" -not -path "*/plugin/include" -type d | head -1)
        if [ -d "$gcc_include_dir" ]; then
          echo "  Found GCC include directory: $gcc_include_dir"
          # Make include directory writable first
          chmod -R u+w toolchain/include/
          
          # Copy only essential headers, not the entire directory tree
          for header in stddef.h stdarg.h stdbool.h stdint.h float.h limits.h iso646.h; do
            if [ -f "$gcc_include_dir/$header" ]; then
              echo "  Copying $header from $gcc_include_dir to toolchain/include/"
              cp "$gcc_include_dir/$header" toolchain/include/ || echo "    Failed to copy $header"
              ls -la "toolchain/include/$header" || echo "    $header not found after copy"
            else
              echo "  Header $header not found in $gcc_include_dir"
            fi
          done
          
          # Also copy to the GCC-expected location
          mkdir -p toolchain/lib/gcc/x86_64-unknown-linux-gnu/14.3.0/include
          for header in stddef.h stdarg.h stdbool.h stdint.h float.h limits.h iso646.h; do
            if [ -f "$gcc_include_dir/$header" ]; then
              cp "$gcc_include_dir/$header" toolchain/lib/gcc/x86_64-unknown-linux-gnu/14.3.0/include/ || echo "    Failed to copy $header to GCC location"
            fi
          done
        else
          echo "  No GCC include directory found"
        fi
      fi
      
      # Copy additional libraries needed for linking
      echo "📚 Copying additional libraries..."
      # Copy startup files from main glibc package
      cp ${pkgs.glibc}/lib/crt*.o toolchain/lib/ 2>/dev/null || true
      # Copy static libraries from glibc.dev
      cp ${pkgs.glibc.dev}/lib/libc.a toolchain/lib/ 2>/dev/null || true
      cp ${pkgs.glibc.dev}/lib/libm.a toolchain/lib/ 2>/dev/null || true
      cp ${pkgs.glibc.dev}/lib/libpthread.a toolchain/lib/ 2>/dev/null || true
      cp ${pkgs.glibc.dev}/lib/libdl.a toolchain/lib/ 2>/dev/null || true
      cp ${pkgs.glibc.dev}/lib/librt.a toolchain/lib/ 2>/dev/null || true
      
      # Copy GCC runtime libraries
      echo "📚 Copying GCC runtime libraries..."
      cp ${pkgs.gcc.cc.lib}/lib/libgcc.a toolchain/lib/ 2>/dev/null || true
      cp ${pkgs.gcc.cc.lib}/lib/libgcc_eh.a toolchain/lib/ 2>/dev/null || true
      if [ -d "${pkgs.gcc.cc}/lib/gcc" ]; then
        find ${pkgs.gcc.cc}/lib/gcc -name "*.o" -exec cp {} toolchain/lib/ \; 2>/dev/null || true
        find ${pkgs.gcc.cc}/lib/gcc -name "*.a" -exec cp {} toolchain/lib/ \; 2>/dev/null || true
      fi
      
      # Create cc symlink (what Rust looks for)
      ln -sf gcc toolchain/bin/cc
      
      # Patch all binaries to use our bundled glibc (skip scripts and symlinks)
      echo "🔧 Patching binaries to use bundled glibc..."
      for binary in toolchain/bin/*; do
        if [[ -f "$binary" && -x "$binary" && ! -L "$binary" ]]; then
          # Check if it's actually an ELF binary before patching
          if file "$binary" | grep -q "ELF"; then
            echo "  Patching $(basename $binary)..."
            patchelf --set-interpreter "$PWD/toolchain/lib64/ld-linux-x86-64.so.2" "$binary" 2>/dev/null || true
          else
            echo "  Skipping $(basename $binary) (not ELF binary)..."
          fi
        fi
      done
      
      # Rename original binaries and create wrappers
      echo "📝 Creating wrapper scripts..."
      
      # Rust wrappers
      mv toolchain/bin/cargo toolchain/bin/cargo.orig
      mv toolchain/bin/rustc toolchain/bin/rustc.orig
      
      # GCC wrappers
      mv toolchain/bin/gcc toolchain/bin/gcc.orig
      mv toolchain/bin/g++ toolchain/bin/g++.orig
      
      # Create cargo wrapper
      cat > toolchain/bin/cargo << 'EOF'
#!/bin/sh
TOOLCHAIN_ROOT="$(dirname "$(dirname "$0")")"
export PATH="$TOOLCHAIN_ROOT/bin:$PATH"
export CC="$TOOLCHAIN_ROOT/bin/gcc"
export CXX="$TOOLCHAIN_ROOT/bin/g++"
export AR="$TOOLCHAIN_ROOT/bin/ar"
export RANLIB="$TOOLCHAIN_ROOT/bin/ranlib"
export C_INCLUDE_PATH="$TOOLCHAIN_ROOT/include"
export CPLUS_INCLUDE_PATH="$TOOLCHAIN_ROOT/include"
export LIBRARY_PATH="$TOOLCHAIN_ROOT/lib"
export LD_LIBRARY_PATH="$TOOLCHAIN_ROOT/lib"
exec "$TOOLCHAIN_ROOT/lib64/ld-linux-x86-64.so.2" --library-path "$TOOLCHAIN_ROOT/lib" "$TOOLCHAIN_ROOT/bin/cargo.orig" "$@"
EOF

      # Create rustc wrapper
      cat > toolchain/bin/rustc << 'EOF'
#!/bin/sh
TOOLCHAIN_ROOT="$(dirname "$(dirname "$0")")"
export PATH="$TOOLCHAIN_ROOT/bin:$PATH"
export CC="$TOOLCHAIN_ROOT/bin/gcc"
export CXX="$TOOLCHAIN_ROOT/bin/g++"
export AR="$TOOLCHAIN_ROOT/bin/ar"
export RANLIB="$TOOLCHAIN_ROOT/bin/ranlib"
export C_INCLUDE_PATH="$TOOLCHAIN_ROOT/include"
export CPLUS_INCLUDE_PATH="$TOOLCHAIN_ROOT/include"
export LIBRARY_PATH="$TOOLCHAIN_ROOT/lib"
export LD_LIBRARY_PATH="$TOOLCHAIN_ROOT/lib"
exec "$TOOLCHAIN_ROOT/lib64/ld-linux-x86-64.so.2" --library-path "$TOOLCHAIN_ROOT/lib" "$TOOLCHAIN_ROOT/bin/rustc.orig" "$@"
EOF

      # Create gcc wrapper
      cat > toolchain/bin/gcc << 'EOF'
#!/bin/sh
TOOLCHAIN_ROOT="$(dirname "$(dirname "$0")")"
export PATH="$TOOLCHAIN_ROOT/bin:$PATH"
export C_INCLUDE_PATH="$TOOLCHAIN_ROOT/include"
export CPLUS_INCLUDE_PATH="$TOOLCHAIN_ROOT/include"
export LIBRARY_PATH="$TOOLCHAIN_ROOT/lib"
export LD_LIBRARY_PATH="$TOOLCHAIN_ROOT/lib"
exec "$TOOLCHAIN_ROOT/lib64/ld-linux-x86-64.so.2" --library-path "$TOOLCHAIN_ROOT/lib" "$TOOLCHAIN_ROOT/bin/gcc.orig" \
  -B"$TOOLCHAIN_ROOT/lib" \
  -I"$TOOLCHAIN_ROOT/include" \
  -L"$TOOLCHAIN_ROOT/lib" \
  "$@"
EOF

      # Create g++ wrapper
      cat > toolchain/bin/g++ << 'EOF'
#!/bin/sh
TOOLCHAIN_ROOT="$(dirname "$(dirname "$0")")"
export PATH="$TOOLCHAIN_ROOT/bin:$PATH"
export C_INCLUDE_PATH="$TOOLCHAIN_ROOT/include"
export CPLUS_INCLUDE_PATH="$TOOLCHAIN_ROOT/include"
export LIBRARY_PATH="$TOOLCHAIN_ROOT/lib"
export LD_LIBRARY_PATH="$TOOLCHAIN_ROOT/lib"
exec "$TOOLCHAIN_ROOT/lib64/ld-linux-x86-64.so.2" --library-path "$TOOLCHAIN_ROOT/lib" "$TOOLCHAIN_ROOT/bin/g++.orig" \
  -B"$TOOLCHAIN_ROOT/lib" \
  -I"$TOOLCHAIN_ROOT/include" \
  -L"$TOOLCHAIN_ROOT/lib" \
  "$@"
EOF

      # Update cc symlink to point to gcc wrapper
      rm -f toolchain/bin/cc
      ln -sf gcc toolchain/bin/cc
      
      chmod +x toolchain/bin/cargo toolchain/bin/rustc toolchain/bin/gcc toolchain/bin/g++
    '';

    verifyPhase = ''
      echo "🔍 Verifying compiler toolchain..."
      
      # Test Rust components
      toolchain/bin/cargo --version || { echo "❌ cargo verification failed"; exit 1; }
      toolchain/bin/rustc --version || { echo "❌ rustc verification failed"; exit 1; }
      
      # Test C compiler components
      toolchain/bin/gcc --version || { echo "❌ gcc verification failed"; exit 1; }
      toolchain/bin/g++ --version || { echo "❌ g++ verification failed"; exit 1; }
      toolchain/bin/cc --version || { echo "❌ cc verification failed"; exit 1; }
      toolchain/bin/ld --version || { echo "❌ ld verification failed"; exit 1; }
      toolchain/bin/ar --version || { echo "❌ ar verification failed"; exit 1; }
      toolchain/bin/make --version || { echo "❌ make verification failed"; exit 1; }
      
      # Test basic C compilation
      echo "🧪 Testing basic C compilation..."
      echo 'int main() { return 0; }' > test.c
      toolchain/bin/gcc -o test test.c || { echo "❌ Basic C compilation failed"; exit 1; }
      ./test || { echo "❌ Basic C program execution failed"; exit 1; }
      rm -f test test.c
      
      # Test that headers are accessible
      echo "📄 Testing header accessibility..."
      echo '#include <stdio.h>' > test_headers.c
      echo 'int main() { printf("Hello\\n"); return 0; }' >> test_headers.c
      toolchain/bin/gcc -o test_headers test_headers.c || { echo "❌ Header compilation failed"; exit 1; }
      ./test_headers | grep -q "Hello" || { echo "❌ Header program execution failed"; exit 1; }
      rm -f test_headers test_headers.c
      
      echo "✅ Compiler toolchain verified with bundled glibc and C compiler"  
    '';
    
    packagePhase = ''
      # Create ext4 filesystem with self-contained compiler toolchain
      echo "🔨 Creating self-contained compiler toolchain ext4 filesystem..."
      mkfs.ext4 -d toolchain -F $out 2097152  # 2GB for compiler toolchain

      echo "✅ Self-contained compiler toolchain filesystem created: $(du -h $out | cut -f1)"
      echo "📦 Contains: Rust (cargo, rustc) + C compiler (gcc, g++, binutils) + headers + libraries"
    '';
  }