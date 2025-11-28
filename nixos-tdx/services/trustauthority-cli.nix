{ lib, stdenv, fetchurl, autoPatchelfHook }:

stdenv.mkDerivation rec {
  pname = "trustauthority-cli";
  version = "1.10.1";

  src = fetchurl {
    url = "https://github.com/intel/trustauthority-client-for-go/releases/download/v${version}/trustauthority-cli-v${version}.tar.gz";
    hash = "sha256-0kpzapxm0xhf7hjg7n7xxvbahvvj5c0lzm9dr1qq89lnxvdmm1yk";
  };

  nativeBuildInputs = [ autoPatchelfHook ];

  # The tarball is actually a plain tar (not gzipped despite the .tar.gz extension)
  unpackPhase = ''
    tar xf $src
  '';

  installPhase = ''
    mkdir -p $out/bin
    install -m755 trustauthority-cli $out/bin/trustauthority-cli
  '';

  meta = with lib; {
    description = "Intel Trust Authority Attestation Client CLI for TDX";
    homepage = "https://github.com/intel/trustauthority-client-for-go";
    license = licenses.bsd3;
    platforms = [ "x86_64-linux" ];
    mainProgram = "trustauthority-cli";
  };
}
