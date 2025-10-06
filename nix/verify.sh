#!/bin/bash
set -e

COMMAND=${1:-verify}

case "$COMMAND" in
"uefi-image")
  BOOT_IMG=${2:-result/boot.img}
  TOOLS_IMG=${3:-result/tools.img}
  TMP_IMG="/tmp/$(basename $BOOT_IMG)"
  TMP_TOOLS="/tmp/$(basename $TOOLS_IMG)"
  echo "🖥️ Booting UEFI image: $BOOT_IMG"
  echo "📁 Copying to temporary location: $TMP_IMG"
  echo "📁 Copying tools image: $TOOLS_IMG"
  cp "$BOOT_IMG" "$TMP_IMG"
  [ -f "$TOOLS_IMG" ] && cp "$TOOLS_IMG" "$TMP_TOOLS"
  chmod +rwx "$TMP_IMG"
  [ -f "$TMP_TOOLS" ] && chmod +rwx "$TMP_TOOLS"
  qemu-system-x86_64 -accel kvm -cpu host -bios result/OVMF_DEBUG.fd -m 8G -smp 4 -drive "file=$TMP_IMG,format=raw,if=virtio" $(if [ -f "$TMP_TOOLS" ]; then echo "-drive file=$TMP_TOOLS,format=raw,if=virtio"; fi)
  ;;
"verify")
  SYMLINK=${2:-result}

  echo "🔍 Comprehensive verification of TDX static userspace..."

  # Check file sizes
  echo "📊 File sizes:"
  echo "  bzImage: $(numfmt --to=iec $(wc -c <$SYMLINK/bzImage))"
  echo "  rootfs.img: $(numfmt --to=iec $(wc -c <$SYMLINK/rootfs.img))"
  echo "  Total: $(numfmt --to=iec $(($(wc -c <$SYMLINK/bzImage) + $(wc -c <$SYMLINK/rootfs.img))))"

  # Check for /nix/store references
  echo ""
  echo "🔍 Checking for /nix/store references..."
  KERNEL_REFS=$(strings $SYMLINK/bzImage | grep "/nix/store" | wc -l)
  ROOTFS_REFS=$(zcat $SYMLINK/rootfs.img | strings | grep "/nix/store" | wc -l)

  echo "📊 Store references found: kernel=$KERNEL_REFS, rootfs=$ROOTFS_REFS"

  if [ "$KERNEL_REFS" -gt 0 ]; then
    echo ""
    echo "🔍 Kernel /nix/store references:"
    strings $SYMLINK/bzImage | grep "/nix/store" | sort -u | head -20
    if [ "$KERNEL_REFS" -gt 20 ]; then
      echo "  ... and $((KERNEL_REFS - 20)) more"
    fi
  fi

  if [ "$ROOTFS_REFS" -gt 0 ]; then
    echo ""
    echo "🔍 Rootfs /nix/store references:"
    zcat $SYMLINK/rootfs.img | strings | grep "/nix/store" | sort -u | head -20
    if [ "$ROOTFS_REFS" -gt 20 ]; then
      echo "  ... and $((ROOTFS_REFS - 20)) more"
    fi
  fi

  if [ "$KERNEL_REFS" -eq 0 ] && [ "$ROOTFS_REFS" -eq 0 ]; then
    echo "✅ Clean build - no store references found"
  else
    echo "❌ Store references found: kernel=$KERNEL_REFS, rootfs=$ROOTFS_REFS"
    exit 1
  fi
  ;;

*)
  echo "Usage: $0 uefi-image [boot.img] | verify"
  ;;
esac
