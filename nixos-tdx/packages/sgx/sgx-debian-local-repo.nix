{ fetchurl }:

# Base package that fetches Intel's SGX/TDX .deb repository
# Used by other packages to extract specific .deb files
fetchurl {
  url = "https://download.01.org/intel-sgx/latest/linux-latest/distro/ubuntu24.04-server/sgx_debian_local_repo.tgz";
  sha256 = "sha256-/FtFsVWJd5qDZFf9sBqHBm65xDsfjgKQLdLfJP5EZPk=";
}
