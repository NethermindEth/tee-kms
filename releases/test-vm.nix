{ pkgs ? import (fetchTarball {
    # NixOS 25.11 release (commit: d355f89e) -- Updated: 2025-01-05
    url = "https://github.com/NixOS/nixpkgs/archive/d355f89e0014e51c9511298089d7ab55fd6f7056.tar.gz";
    sha256 = "01nxz6adq7lbpsidak1y2nrlvi8f7ds89zfn33bwfqfy4r2gkzhr";
  }) { }
}:

let
  inherit (pkgs) lib stdenv buildPackages fetchFromGitHub applyPatches fetchpatch;
  inherit (pkgs.linuxKernel) buildLinux;

  rustWorkspace = pkgs.pkgsStatic.rustPlatform.buildRustPackage {
    pname = "tee-kms-workspace";
    version = "1.0.0-preview";

    src = lib.cleanSourceWith {
      src = ../.;
      filter = path: type:
        let
          baseName = baseNameOf path;
          relativePath = lib.removePrefix (toString ../. + "/") (toString path);
        in
          # Include workspace files
          (baseName == "Cargo.toml") ||
          (baseName == "Cargo.lock") ||
          (baseName == "rust-toolchain.toml") ||
          # Include all crates directory contents
          (lib.hasPrefix "crates/" relativePath) ||
          # Include if it's the crates directory itself
          (baseName == "crates" && type == "directory");
    };

    cargoLock.lockFile = ../Cargo.lock;

    nativeBuildInputs = with pkgs.buildPackages; [ pkg-config];

    buildInputs = with pkgs.pkgsStatic; [openssl];

    cargoBuildFlags = [ "--workspace" "--bins" ];

    doCheck = false;  # Don't run tests during build (they require TDX hardware)

    enableParallelBuilding = true;

    # Static linking configuration
    CARGO_BUILD_TARGET = "x86_64-unknown-linux-musl";
    CARGO_BUILD_RUSTFLAGS = "-C target-feature=+crt-static";

    # OpenSSL configuration for musl static linking
    OPENSSL_STATIC = "1";
    OPENSSL_LIB_DIR = "${pkgs.pkgsStatic.openssl.out}/lib";
    OPENSSL_INCLUDE_DIR = "${pkgs.pkgsStatic.openssl.dev}/include";
    OPENSSL_DIR = "${pkgs.pkgsStatic.openssl.dev}";
    PKG_CONFIG_ALL_STATIC = "1";

    meta = {
      description = "TEE KMS workspace binaries";
      platforms = [ "x86_64-linux" ];
    };
  };

  osRelease = pkgs.writeText "os-release" (lib.generators.toKeyValue {} {
    ID = "nixos";
    NAME = "TDX Guardian";
    VERSION = "1.0";
    PRETTY_NAME = "TDX Guardian 1.0";
    BUILD_ID = "tdx-guardian-1.0";
  });

  staticBusybox = pkgs.pkgsStatic.busybox.override { enableStatic = true; };

  staticOpenSSH = (pkgs.pkgsStatic.openssh.override {
    withPAM = false;
    withKerberos = false;
    withFIDO = false;
    withLdns = false;
  }).overrideAttrs (old: {
    configureFlags = old.configureFlags or [] ++ [
      "--with-privsep-user=nobody"
      "--with-privsep-path=/var/empty"
      "--disable-lastlog"
      "--disable-utmp"
      "--disable-utmpx"
      "--disable-wtmp"
      "--disable-wtmpx"
    ];
  });

  initProgram = pkgs.runCommand "init" {
    nativeBuildInputs = [ pkgs.pkgsStatic.stdenv.cc ];
  } ''
    $CC -static -O2 -s -o $out ${pkgs.writeText "init.c" ''
      #include <sys/mount.h>
      #include <unistd.h>
      #include <stdlib.h>
      #include <stdio.h>

      int main() {
          printf("TDX Static Userspace\n");

          mount("proc", "/proc", "proc", 0, NULL);
          mount("sysfs", "/sys", "sysfs", 0, NULL);
          mount("dev", "/dev", "devtmpfs", 0, NULL);
          mount("tmpfs", "/tmp", "tmpfs", 0, NULL);
          mount("tmpfs", "/run", "tmpfs", 0, NULL);
          mount("tmpfs", "/var", "tmpfs", 0, NULL);
          mount("configfs", "/sys/kernel/config", "configfs", 0, NULL);

          printf("SSH setup...\n");
          system("mkdir -p /var/empty");
          system("/usr/bin/ssh-keygen -t ed25519 -f /etc/ssh/ssh_host_ed25519_key -N \"\" >/dev/null 2>&1");
          system("/usr/bin/sshd -f /etc/ssh/sshd_config");

          printf("Network (DHCP)...\n");
          system("ip link set lo up");
          system("ip link set eth0 up");
          system("udhcpc -i eth0 -q");

          printf("Creating log directory...\n");
          system("mkdir -p /var/log");

          printf("Starting Guardian service (foreground with auto-restart)...\n");
          while(1) {
              int status = system("/bin/guardian >> /var/log/guardian.log 2>&1");
              printf("Guardian exited with status %d, restarting in 5 seconds...\n", status);
              sleep(5);
          }
      }
    ''}
  '';

  initfs = pkgs.makeInitrd {
    name = "initfs";
    compressor = "gzip -9n";  # -n for deterministic compression (no timestamps)
    contents = [
      { object = initProgram; symlink = "/init"; }
      { object = "${staticBusybox}/bin/busybox"; symlink = "/bin/busybox"; }
      { object = staticOpenSSH; symlink = "/usr"; }
      { object = pkgs.cacert; symlink = "/etc/ssl"; }
      # Add all workspace binaries
      { object = "${rustWorkspace}/bin/tdx-info"; symlink = "/bin/tdx-info"; }
      { object = "${rustWorkspace}/bin/guardian"; symlink = "/bin/guardian"; }
    ];
    prepend = [
      (pkgs.runCommand "initrd-config" {
        nativeBuildInputs = [ pkgs.cpio pkgs.findutils ];
        SOURCE_DATE_EPOCH = "1";   # Ensure reproducible timestamps
        passAsFile = [ "passwdContents" "groupContents" "sshdConfigContents" ];
        passwdContents = ''
          root::0:0:root:/:/bin/sh
          nobody:x:65534:65534:nobody:/var/empty:/bin/false
        '';
        groupContents = ''
          root:x:0:
          nobody:x:65534:
        '';
        sshdConfigContents = lib.generators.toKeyValue {} {
          Port = 22;
          PermitRootLogin = "yes";
          PasswordAuthentication = "yes";
          PermitEmptyPasswords = "yes";
          PubkeyAuthentication = "no";
          HostKey = "/etc/ssh/ssh_host_ed25519_key";
          StrictModes = "no";
        };
      } ''
        export SOURCE_DATE_EPOCH=1
        mkdir -p staging/{bin,sbin,etc/ssh}

        cd staging/bin   # BusyBox symlinks
        for applet in $(${staticBusybox}/bin/busybox --list-full | grep -v '^sbin/'); do
          ln -sf busybox $(basename $applet)
        done
        cd -

        mkdir -p staging/sbin
        cd staging/sbin
        for applet in $(${staticBusybox}/bin/busybox --list-full | grep '^sbin/'); do
          ln -sf ../bin/busybox $(basename $applet)
        done
        cd -

        # System files from passAsFile
        cp "$passwdContentsPath" staging/etc/passwd
        cp "$groupContentsPath" staging/etc/group
        cp "$sshdConfigContentsPath" staging/etc/ssh/sshd_config

        # Package as uncompressed cpio with deterministic ordering
        (cd staging && find . -print0 | sort -z | cpio --null -o -H newc --reproducible) > $out
      '')
    ];
  };

  kernel = let
    version = "6.18";
    modDirVersion = "6.18.0-custom";

    src = pkgs.fetchurl {
      url = "mirror://kernel/linux/kernel/v6.x/linux-${version}.tar.xz";
      sha256 = "sha256-kQakYF2p4x/xdlnZWHgrgV+VkaswjQOw7iGq1sfc7Us=";
    };

    kernelConfig = (buildLinux rec {
      inherit version modDirVersion src;

      defconfig = "allnoconfig";
      enableCommonConfig = false;

      structuredExtraConfig = with lib.kernel; {
        # TDX Guest Requirements
        "64BIT" = yes;
        X86_64 = yes;
        CPU_SUP_INTEL = yes;
        X86_X2APIC = yes;

        HYPERVISOR_GUEST = yes;
        KVM_GUEST = yes;
        PARAVIRT = yes;

        ACPI = yes;
        EFI = yes;
        EFI_STUB = yes;

        INTEL_TDX_GUEST = yes;
        VIRT_DRIVERS = yes;
        TDX_GUEST_DRIVER = yes;  # This selects TSM_REPORTS and CONFIGFS_FS

        # Networking
        INET = yes;
        PACKET = yes;
        NETFILTER = yes;
        UNIX = yes;
        NET_CORE = yes;
        ETHERNET = yes;

        # Virtualization
        MMU = yes;
        PCI = yes;
        PCI_MSI = yes;
        NET = yes;
        NETDEVICES = yes;

        VIRTIO_MENU = yes;
        VIRTIO_PCI = yes;
        VIRTIO_BLK = yes;
        VIRTIO_NET = yes;
        VIRTIO_CONSOLE = yes;

        BLOCK = yes;
        BLK_DEV = yes;
        BLK_DEV_LOOP = yes;
        BLK_DEV_RAM = yes;
        BLK_DEV_INITRD = yes;

        # Filesystems
        DEVTMPFS = yes;
        TMPFS = yes;
        PROC_FS = yes;
        SYSFS = yes;
        EXT4_FS = yes;
        VFAT_FS = yes;

        # Binary execution
        BINFMT_ELF = yes;
        BINFMT_SCRIPT = yes;

        # Console/TTY
        PRINTK = yes;
        TTY = yes;
        SERIAL_8250 = yes;
        SERIAL_8250_CONSOLE = yes;

        # Multicore & Performance Optimizations
        SMP = yes;
        NR_CPUS = lib.kernel.freeform "64";
        SCHED_MC = yes;
        SCHED_SMT = yes;
        SCHED_CORE = yes;

        QUEUED_SPINLOCKS = yes;
        QUEUED_RWLOCKS = yes;
        TREE_RCU = yes;

        IRQ_TIME_ACCOUNTING = yes;
        PREEMPT = yes;
        HZ_1000 = yes;
        NO_HZ_IDLE = yes;
        NUMA = yes;

        TRANSPARENT_HUGEPAGE = yes;
        COMPACTION = yes;

        # Deterministic build config
        BUILD_SALT = lib.kernel.freeform "";
        LOCALVERSION = lib.kernel.freeform "-custom";
        LOCALVERSION_AUTO = no;
        STRIP_ASM_SYMS = yes;

        # Namespace support (needed by dev tools)
        NAMESPACES = yes;
        UTS_NS = yes;
        PID_NS = yes;
        NET_NS = yes;
        USER_NS = yes;
        PERF_EVENTS = yes;
      };
    }).passthru.configfile;
  in
    (pkgs.callPackage "${pkgs.path}/pkgs/os-specific/linux/kernel/manual-config.nix" {}) {
      inherit version modDirVersion src;
      configfile = kernelConfig;

      # Override to disable modules
      config = {
        CONFIG_MODULES = "n";
        CONFIG_FW_LOADER = "y";
        CONFIG_RUST = "n";
      };
    };

  firmware = stdenv.mkDerivation {
    name = "edk2-tdx-debug";

    # Reproducible build environment
    SOURCE_DATE_EPOCH = "1";

    src = applyPatches {
      name = "edk2-tdx-src";
      src = fetchFromGitHub {
        owner = "tianocore";
        repo = "edk2";
        rev = "edk2-stable202505";
        fetchSubmodules = true;
        hash = "sha256-VuiEqVpG/k7pfy0cOC6XmY+8NBtU/OHdDB9Y52tyNe8=";
      };

      patches = [
        (fetchpatch {
          url = "https://src.fedoraproject.org/rpms/edk2/raw/08f2354cd280b4ce5a7888aa85cf520e042955c3/f/0021-Tweak-the-tools_def-to-support-cross-compiling.patch";
          hash = "sha256-E1/fiFNVx0aB1kOej2DJ2DlBIs9tAAcxoedym2Zhjxw=";
        })
        (fetchpatch {
          name = "fix-cross-compilation-antlr-dlg.patch";
          url = "https://github.com/tianocore/edk2/commit/a34ff4a8f69a7b8a52b9b299153a8fac702c7df1.patch";
          hash = "sha256-u+niqwjuLV5tNPykW4xhb7PW2XvUmXhx5uvftG1UIbU=";
        })
      ];

      postPatch = ''
        substituteInPlace BaseTools/Conf/tools_def.template --replace-fail \
          'DEFINE CLANGPDB_WARNING_OVERRIDES    = ' \
          'DEFINE CLANGPDB_WARNING_OVERRIDES    = -Wno-unneeded-internal-declaration '
      '';
    };

    nativeBuildInputs = with pkgs; [ python3 nasm perl bc acpica-tools ];
    buildInputs = [ pkgs.util-linuxMinimal pkgs.util-linuxMinimal.dev ];

    depsBuildBuild = [ buildPackages.stdenv.cc buildPackages.bash ];
    strictDeps = true;

    GCC5_X64_PREFIX = stdenv.cc.targetPrefix;
    PYTHON_COMMAND = "${buildPackages.python3}/bin/python3";

    env.NIX_CFLAGS_COMPILE = "-Wno-return-type" +
      lib.optionalString (stdenv.cc.isGNU) " -Wno-error=stringop-truncation";

    hardeningDisable = [ "format" "fortify" ];

    preConfigure = ''
      export WORKSPACE="$PWD"
      export PACKAGES_PATH="$WORKSPACE"
      export EDK_TOOLS_PATH="$WORKSPACE/BaseTools"

      export BUILD_CC="${buildPackages.stdenv.cc}/bin/gcc"
      export CC="${stdenv.cc}/bin/${stdenv.cc.targetPrefix}gcc"
      export CXX="${stdenv.cc}/bin/${stdenv.cc.targetPrefix}g++"
      export AR="${stdenv.cc.bintools.bintools}/bin/${stdenv.cc.targetPrefix}ar"
      export LD="${stdenv.cc.bintools.bintools}/bin/${stdenv.cc.targetPrefix}ld"
    '';

    buildPhase = ''
      make -C BaseTools -j$(nproc)

      for i in BaseTools/BinWrappers/PosixLike/*; do
        [ -f "$i" ] && chmod +x "$i" && patchShebangs --build "$i"
      done

      patchShebangs --build BaseTools/BinPipWrappers/PosixLike/* || true
      patchShebangs --build BaseTools/Source/Python/* || true

      source ./edksetup.sh BaseTools

      build -a X64 -b DEBUG -t GCC5 -p OvmfPkg/IntelTdx/IntelTdxX64.dsc -n $(nproc) \
        -D SECURE_BOOT_ENABLE=FALSE \
        -D BUILD_SHELL=TRUE
    '';

    installPhase = ''
      mkdir -p $out
      cp Build/IntelTdx/DEBUG_GCC5/FV/OVMF.fd $out/OVMF.fd
    '';

    enableParallelBuilding = true;
  };

  unifiedKernelImage = pkgs.runCommand "uki" {
    nativeBuildInputs = [ (pkgs.systemd.override { withUkify = true; }) ];
  } ''
    export SOURCE_DATE_EPOCH=1
    mkdir -p $out

    ukify build \
      --linux=${kernel}/bzImage \
      --initrd=${initfs}/initrd \
      --cmdline="init=/init console=ttyS0,115200 earlyprintk=serial debug ignore_loglevel rw" \
      --os-release=@${osRelease} \
      --output=$out/BOOTX64.EFI
  '';

  boot-image = stdenv.mkDerivation {
    name = "tdx-boot-image";
    dontUnpack = true;
    dontConfigure = true;
    dontPatch = true;
    nativeBuildInputs = with pkgs; [ mtools gptfdisk dosfstools util-linux ];

    MTOOLSRC = pkgs.writeText "mtoolsrc" ''
      mtools_skip_check=1
      mtools_fat_compatibility=1
    '';

    buildPhase = ''
      # Reproducibility: Force all timestamps to epoch
      export SOURCE_DATE_EPOCH=1
      export MTOOLSRC=$MTOOLSRC

      # Calculate required disk size based on UKI size with overhead
      UKI_SIZE=$(stat -c %s ${unifiedKernelImage}/BOOTX64.EFI)

      # Overhead breakdown:
      # - 1 MiB for GPT tables and alignment (2048 sectors before partition)
      # - 512 KiB for FAT32 metadata (FAT tables, root directory)
      # - 34 sectors (17 KiB) for backup GPT at end
      # - Round up to next 16 MiB boundary for clean sector alignment
      GPT_OVERHEAD=$((1024 * 1024))  # 1 MiB for primary GPT + alignment
      FAT_OVERHEAD=$((512 * 1024))   # 512 KiB for FAT32 structures
      BACKUP_GPT=$((34 * 512))       # 17 KiB for backup GPT

      MIN_SIZE=$((UKI_SIZE + GPT_OVERHEAD + FAT_OVERHEAD + BACKUP_GPT))
      ROUND_TO=$((16 * 1024 * 1024))
      DISK_SIZE=$(( ((MIN_SIZE + ROUND_TO - 1) / ROUND_TO) * ROUND_TO ))

      echo "=== Disk Size Calculation ==="
      echo "UKI size: $(numfmt --to=iec $UKI_SIZE)"
      echo "Disk size (16 MiB aligned): $(numfmt --to=iec $DISK_SIZE)"
      echo ""

      SECTOR_SIZE=512
      GPT_START=2048  # 1 MiB alignment
      TOTAL_SECTORS=$((DISK_SIZE / SECTOR_SIZE))
      GPT_END_RESERVED=34  # 33 sectors for backup GPT table + 1 for backup header
      USABLE_END=$((TOTAL_SECTORS - GPT_END_RESERVED - 1))
      PART_SECTORS=$((USABLE_END - GPT_START + 1))

      # Deterministic UUIDs for reproducibility
      DISK_UUID="12345678-1234-1234-1234-123456789abc"
      PART_UUID="87654321-4321-4321-4321-cba987654321"

      # Create disk image with calculated size
      dd if=/dev/zero of=boot.img bs=512 count=$TOTAL_SECTORS status=none

      # Verify size before proceeding
      ACTUAL_SIZE=$(stat -c %s boot.img)
      if [ "$ACTUAL_SIZE" -ne "$DISK_SIZE" ]; then
        echo "ERROR: Created image is $ACTUAL_SIZE bytes, expected $DISK_SIZE bytes" >&2
        exit 1
      fi

      # Create GPT partition table
      sgdisk --clear \
        --disk-guid=$DISK_UUID \
        --new=1:$GPT_START:$USABLE_END \
        --typecode=1:EF00 \
        --partition-guid=1:$PART_UUID \
        --change-name=1:"EFI System" \
        boot.img

      # Create FAT32 filesystem
      mkfs.vfat -F 32 -n ESP -i 12345678 --invariant --offset $GPT_START boot.img $PART_SECTORS

      ESP_OFFSET=$((GPT_START * SECTOR_SIZE))

      # Create EFI directory structure and copy UKI
      mmd -i "boot.img@@$ESP_OFFSET" ::/EFI ::/EFI/BOOT
      mcopy -i "boot.img@@$ESP_OFFSET" ${unifiedKernelImage}/BOOTX64.EFI ::/EFI/BOOT/

      echo ""
      echo "TDX UKI Boot Image: $(numfmt --to=iec $FINAL_SIZE)"
      echo "   Partition size: $(numfmt --to=iec $((PART_SECTORS * SECTOR_SIZE)))"
      echo "   Free space: $(numfmt --to=iec $((PART_SECTORS * SECTOR_SIZE - UKI_SIZE)))"
    '';

    installPhase = ''
      mkdir -p $out
      mv boot.img $out/boot.img
    '';
  };

  tools-image = stdenv.mkDerivation {
    name = "tools-image";
    src = ./vm-tools;
    dontUnpack = true;
    nativeBuildInputs = [ pkgs.e2fsprogs ];

    buildPhase = ''
      mkdir -p tools/bin

      for tool in $src/*; do
        if [ -f "$tool" ] && [[ ! "$tool" =~ \.(md|txt|rst)$ ]]; then
          cp "$tool" tools/bin/$(basename "$tool")
          chmod +x tools/bin/$(basename "$tool")
        fi
      done

      dd if=/dev/zero of=tools.img bs=1M count=2048
      mkfs.ext4 -L TOOLS -d tools tools.img
    '';

    installPhase = ''
      mkdir -p $out
      mv tools.img $out/tools.img
    '';
  };

  # Script to extract TDX measurements from production boot image
  extract-measurements = pkgs.writeScriptBin "extract-tdx-measurements" ''
    #!${pkgs.bash}/bin/bash
    set -euo pipefail

    OUTPUT="''${1:-tdx-measurements.txt}"
    TEMP_DIR=$(mktemp -d)

    cleanup() {
      pkill -f "qemu-system.*tdx-measurement-extract" 2>/dev/null || true
      rm -rf "$TEMP_DIR"
    }
    trap cleanup EXIT

    cp ${boot-image}/boot.img "$TEMP_DIR/boot.img"

    qemu-system-x86_64 \
      -name "tdx-measurement-extract" \
      -machine q35,accel=kvm,kernel-irqchip=split,confidential-guest-support=tdx,hpet=off \
      -cpu host -smp 4 -m 4G \
      -object '{"qom-type":"tdx-guest","id":"tdx","quote-generation-socket":{"type":"vsock","cid":"2","port":"4050"}}' \
      -bios ${firmware}/OVMF.fd \
      -drive file="$TEMP_DIR/boot.img",format=raw,if=virtio \
      -netdev user,id=net0,hostfwd=tcp::2222-:22 \
      -device virtio-net-pci,netdev=net0 \
      -display none -daemonize

    echo "Waiting for SSH to be ready..."
    for i in {1..60}; do
      if ssh-keyscan -p 2222 -T 2 localhost 2>/dev/null | grep -q "ssh-ed25519"; then
        sleep 2
        ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
          -o LogLevel=ERROR -p 2222 root@localhost '/bin/tdx-info' | tee "$OUTPUT"
        echo ""
        echo "Measurements saved to: $OUTPUT"
        exit 0
      fi
      sleep 2
    done

    echo "ERROR: Timeout waiting for SSH to be ready" >&2
    exit 1
  '';

  all = stdenv.mkDerivation {
    pname = "tdx-vm-artifacts";
    version = "1.0.0-preview";
    dontUnpack = true;

    installPhase = ''
      mkdir -p $out

      ln -s ${kernel}/bzImage $out/bzImage
      ln -s ${initfs}/initrd $out/rootfs.img
      ln -s ${firmware}/OVMF.fd $out/OVMF_DEBUG.fd
      ln -s ${boot-image}/boot.img $out/boot.img
      ln -s ${extract-measurements}/bin/extract-tdx-measurements $out/extract-tdx-measurements
    '';
  };

in {
  # Expose individual components for reproducibility testing
  inherit kernel initfs firmware boot-image tools-image extract-measurements rustWorkspace all;

  # Convenience: default output points to combined artifacts
  default = all;
}
