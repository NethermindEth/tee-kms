# Generic builder for Intel SGX/TDX packages from pre-unpacked Debian repository
# All packages use the same pattern: reference unpacked .deb contents, autoPatchelf, install
{ lib, stdenv, autoPatchelfHook, makeWrapper ? null, sgxDebianRepo }:

{ pname
, version
, debPath          # e.g., "pool/main/libs/libsgx-enclave-common"
, buildInputs ? []
, nativeBuildInputs ? []
, installPhase ? null
, dontPatchELF ? false
, dontStrip ? false
, dontAutoPatchelf ? false
, meta ? {}
}:

stdenv.mkDerivation {
  inherit pname version dontPatchELF dontStrip dontAutoPatchelf;
  
  # No source needed - we reference the pre-unpacked repo directly
  dontUnpack = true;
  
  nativeBuildInputs = 
    (if dontAutoPatchelf then [] else [ autoPatchelfHook ]) 
    ++ (if makeWrapper != null then [ makeWrapper ] else [])
    ++ nativeBuildInputs;
  
  buildInputs = [ stdenv.cc.cc.lib ] ++ buildInputs;
  
  # Default installPhase: copy libraries from unpacked location
  # Can be overridden for packages with special needs (binaries, configs, etc.)
  installPhase = if installPhase != null then installPhase else ''
    runHook preInstall
    
    mkdir -p $out/lib
    cp -r ${sgxDebianRepo}/sgx_debian_local_repo/${debPath}/unpacked/usr/lib/x86_64-linux-gnu/* $out/lib/ || true
    
    runHook postInstall
  '';
  
  meta = with lib; {
    homepage = "https://github.com/intel/linux-sgx";
    license = licenses.bsd3;
    platforms = platforms.linux;
  } // meta;
}
