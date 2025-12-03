{ fetchurl, stdenv, dpkg }:

# Pre-unpack all Intel SGX .deb packages from the Debian repo
# This allows downstream packages to skip the unpackPhase entirely
stdenv.mkDerivation {
  name = "sgx-debian-repo-unpacked";
  
  src = fetchurl {
    url = "https://download.01.org/intel-sgx/latest/linux-latest/distro/ubuntu24.04-server/sgx_debian_local_repo.tgz";
    sha256 = "sha256-/FtFsVWJd5qDZFf9sBqHBm65xDsfjgKQLdLfJP5EZPk=";
  };
  
  nativeBuildInputs = [ dpkg ];
  
  buildPhase = ''
    runHook preBuild
    
    # Unpack all .deb files in place within the source directory
    # Each .deb gets unpacked to a subdirectory named "unpacked" next to it
    find pool -name "*.deb" | while read deb; do
      dir=$(dirname "$deb")
      pkgname=$(basename "$deb" .deb)
      mkdir -p "$dir/unpacked"
      dpkg-deb -x "$deb" "$dir/unpacked"
    done
    
    runHook postBuild
  '';
  
  installPhase = ''
    runHook preInstall
    
    mkdir -p $out/sgx_debian_local_repo
    # Copy the entire repo structure with unpacked contents
    cp -r * $out/sgx_debian_local_repo/
    
    runHook postInstall
  '';
  
  meta = {
    description = "Intel SGX/TDX Debian repository with pre-unpacked .deb packages";
  };
}
