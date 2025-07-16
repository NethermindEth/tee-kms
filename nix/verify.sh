#!/bin/bash
set -e

SYMLINK=${1:-result}

echo "🔍 Comprehensive verification of TDX static userspace..."

# Check file sizes
echo "📊 File sizes:"
echo "  vmlinux: $(numfmt --to=iec $(wc -c <$SYMLINK/vmlinux))"
echo "  rootfs.img: $(numfmt --to=iec $(wc -c <$SYMLINK/rootfs.img))"
echo "  Total: $(numfmt --to=iec $(($(wc -c <$SYMLINK/vmlinux) + $(wc -c <$SYMLINK/rootfs.img))))"

# Check for /nix/store references
echo ""
echo "🔍 Checking for /nix/store references..."
KERNEL_REFS=$(strings $SYMLINK/vmlinux | grep "/nix/store" | wc -l)
ROOTFS_REFS=$(zcat $SYMLINK/rootfs.img | strings | grep "/nix/store" | wc -l)

echo "📊 Store references found: kernel=$KERNEL_REFS, rootfs=$ROOTFS_REFS"

if [ "$KERNEL_REFS" -gt 0 ]; then
  echo ""
  echo "🔍 Kernel /nix/store references:"
  strings $SYMLINK/vmlinux | grep "/nix/store" | sort -u | head -20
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
