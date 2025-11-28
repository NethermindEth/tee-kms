{ stdenv, fetchurl, autoPatchelfHook }:

stdenv.mkDerivation rec {
  pname = "trustauthority-cli";
  version = "1.10.1";

  src = fetchurl {
    url = "https://github.com/intel/trustauthority-client-for-go/releases/download/v${version}/trustauthority-cli-v${version}.tar.gz";
    sha256 = "0kpzapxm0xhf7hjg7n7xxvbahvvj5c0lzm9dr1qq89lnxvdmm1yk";
  };

  sourceRoot = ".";

  nativeBuildInputs = [ autoPatchelfHook ];

  dontConfigure = true;
  dontBuild = true;

  installPhase = ''
    runHook preInstall
    mkdir -p $out/bin
    install -Dm755 trustauthority-cli $out/bin/trustauthority-cli
    runHook postInstall
  '';

  meta = {
    description = "Intel Trust Authority Attestation Client CLI for TDX";
    homepage = "https://github.com/intel/trustauthority-client-for-go";
  };
}
