# QEMU with Confidential Computing Support
#
# Unified QEMU build supporting Intel TDX and AMD SEV-SNP.
# Features are enabled via boolean flags to produce minimal, purpose-built binaries.
#
# Usage:
#   # Full confidential computing support
#   qemu = callPackage ./qemu.nix { tdxSupport = true; sevSnpSupport = true; };
#
#   # TDX-only build
#   qemu-tdx = callPackage ./qemu.nix { tdxSupport = true; };
#
#   # SEV-SNP-only build
#   qemu-sev = callPackage ./qemu.nix { sevSnpSupport = true; };

{ lib
, stdenv
, fetchurl

  # Build tools
, makeWrapper
, removeReferencesTo
, pkg-config
, meson
, ninja
, python3
, bison
, flex
, perl
, dtc

  # Core dependencies
, glib
, gnutls
, zlib
, pixman
, libslirp
, numactl
, liburing
, libcap_ng
, libcap
, attr
, libaio

  # Feature toggles
, tdxSupport ? false
, sevSnpSupport ? false
, vfioPassthrough ? true
, igvmSupport ? false
, vncSupport ? false
, spiceSupport ? false
}:

let
  version = "10.1.1";

  # Build feature description for metadata
  enabledFeatures = lib.concatStringsSep ", " (lib.filter (x: x != "") [
    (lib.optionalString tdxSupport "TDX")
    (lib.optionalString sevSnpSupport "SEV-SNP")
    (lib.optionalString vfioPassthrough "VFIO")
    (lib.optionalString igvmSupport "IGVM")
    (lib.optionalString vncSupport "VNC")
    (lib.optionalString spiceSupport "SPICE")
  ]);

in
stdenv.mkDerivation {
  pname = "qemu-coco";
  inherit version;

  src = fetchurl {
    url = "https://download.qemu.org/qemu-${version}.tar.xz";
    hash = "sha256-5WuT2VlTqbamTRmF287fsH3FTZLFC3kSUmaTU2xYmSM=";
  };

  # QEMU 10.1 uses hybrid meson+configure build system
  dontUseMesonConfigure = true;
  dontAddStaticConfigureFlags = true;

  nativeBuildInputs = [
    makeWrapper
    removeReferencesTo
    pkg-config
    meson
    ninja
    python3
    bison
    flex
    perl
    dtc
  ];

  buildInputs = [
    # Core QEMU dependencies
    glib
    gnutls
    zlib
    pixman
    dtc

    # Confidential computing essentials
    libslirp
    numactl
    liburing

    # Linux host requirements
    libcap_ng
    libcap
    attr
    libaio
  ];

  # Enable TDX/SEV device configuration
  postPatch = ''
    ${lib.optionalString tdxSupport ''
      # Enable TDX in device configuration
      substituteInPlace configs/devices/i386-softmmu/default.mak \
        --replace '#CONFIG_TDX=n' 'CONFIG_TDX=y'
      echo "Enabled: TDX device support"
    ''}

    ${lib.optionalString sevSnpSupport ''
      # SEV is enabled by default in QEMU when KVM is present
      # SEV-SNP requires QEMU 9.1+ (we're on 10.1)
      echo "Enabled: SEV-SNP support (built-in)"
    ''}
  '';

  preConfigure = ''
    unset CPP  # interferes with dependency calculation
    chmod +x ./scripts/shaderinclude.py
    patchShebangs .

    # Avoid conflicts with libc++ include for <version>
    mv VERSION QEMU_VERSION
    substituteInPlace configure \
      --replace '$source_path/VERSION' '$source_path/QEMU_VERSION'
    substituteInPlace meson.build \
      --replace "'VERSION'" "'QEMU_VERSION'"
  '';

  configureFlags = [
    # Target: x86_64 system emulation only
    "--target-list=x86_64-softmmu"

    # Output directories
    "--prefix=${placeholder "out"}"
    "--datadir=${placeholder "out"}/share"
    "--firmwarepath=${placeholder "out"}/share/qemu-firmware"

    # Core features (always enabled)
    "--enable-kvm"
    "--enable-numa"
    "--enable-linux-aio"
    "--enable-linux-io-uring"
    "--enable-gnutls"
    "--enable-slirp"
    "--enable-pixman"
    "--enable-attr"

    # Performance
    "--with-coroutine=ucontext"
    "--enable-malloc-trim"
    "--enable-coroutine-pool"

    # Disable user emulation
    "--disable-user"
    "--disable-linux-user"
    "--disable-bsd-user"

    # Disable unnecessary features
    "--disable-guest-agent"
    "--disable-docs"

    # Disable UI (unless explicitly enabled)
    "--disable-gtk"
    "--disable-sdl"
    "--disable-cocoa"
    "--disable-curses"

    # Disable audio
    "--disable-pa"
    "--disable-alsa"
    "--disable-jack"
    "--disable-pipewire"
    "--disable-coreaudio"
    "--disable-dsound"
    "--disable-oss"

    # Disable USB (not needed for CC)
    "--disable-smartcard"
    "--disable-usb-redir"
    "--disable-libusb"

    # Disable graphics
    "--disable-opengl"
    "--disable-virglrenderer"
    "--disable-rutabaga-gfx"

    # Disable network storage protocols
    "--disable-rbd"
    "--disable-glusterfs"
    "--disable-libiscsi"
    "--disable-libnfs"
    "--disable-libssh"
    "--disable-curl"

    # Use gnutls, disable alternatives
    "--disable-gcrypt"
    "--disable-nettle"

    # System directories
    "--localstatedir=/var"
    "--sysconfdir=/etc"
  ]
  # IGVM support for SVSM
  ++ lib.optionals igvmSupport [
    "--enable-igvm"
  ]
  # VNC support
  ++ lib.optionals vncSupport [
    "--enable-vnc"
  ]
  ++ lib.optionals (!vncSupport) [
    "--disable-vnc"
  ]
  # SPICE support
  ++ lib.optionals spiceSupport [
    "--enable-spice"
  ]
  ++ lib.optionals (!spiceSupport) [
    "--disable-spice"
  ];

  # Meson runs from build directory
  preBuild = "cd build";

  doCheck = false;

  postInstall = ''
    echo "========================================="
    echo "QEMU Confidential Computing Build"
    echo "========================================="
    echo "Version: ${version}"
    echo "Features: ${enabledFeatures}"
    echo ""

    ${lib.optionalString tdxSupport ''
      echo -n "TDX Guest Object: "
      if $out/bin/qemu-system-x86_64 -object help 2>/dev/null | grep -q "tdx-guest"; then
        echo "Available"
      else
        echo "MISSING - BUILD FAILED"
        exit 1
      fi
    ''}

    ${lib.optionalString sevSnpSupport ''
      echo -n "SEV-SNP Guest Object: "
      if $out/bin/qemu-system-x86_64 -object help 2>/dev/null | grep -q "sev-snp-guest"; then
        echo "Available"
      else
        echo "MISSING - BUILD FAILED"
        exit 1
      fi
    ''}

    echo -n "Confidential Guest Support: "
    if $out/bin/qemu-system-x86_64 -machine q35,help 2>/dev/null | grep -q "confidential-guest-support"; then
      echo "Available"
    else
      echo "MISSING - BUILD FAILED"
      exit 1
    fi

    echo ""
    echo -n "Version: "
    $out/bin/qemu-system-x86_64 --version | head -1
    echo "========================================="

    # Create firmware directories
    mkdir -p $out/share/qemu
    mkdir -p $out/share/qemu-firmware
  '';

  passthru = {
    inherit tdxSupport sevSnpSupport vfioPassthrough igvmSupport;
  };

  meta = with lib; {
    description = "QEMU with confidential computing support"
      + lib.optionalString (enabledFeatures != "") " (${enabledFeatures})";
    longDescription = ''
      QEMU build configured for confidential computing workloads.

      Enabled features: ${if enabledFeatures != "" then enabledFeatures else "base only"}

      Requirements:
      ${lib.optionalString tdxSupport "- Intel TDX: 5th Gen Xeon (Emerald Rapids) or newer, Linux 6.7+"}
      ${lib.optionalString sevSnpSupport "- AMD SEV-SNP: EPYC Milan (7003) or newer, Linux 6.11+"}
    '';
    homepage = "https://www.qemu.org/";
    license = licenses.gpl2Plus;
    platforms = platforms.linux;
    mainProgram = "qemu-system-x86_64";
  };
}
