#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

build-test-vm() {
  echo "🔧 Building TDX Test VM artifacts..."

  # Dereference symlinks in vm-tools/
  if [ -d "$PROJECT_ROOT/vm-tools" ]; then
    echo "📦 Dereferencing bundles..."
    cd "$PROJECT_ROOT/vm-tools"
    for f in *; do
      [ -L "$f" ] && cp -L "$f" "$f.tmp" && mv "$f.tmp" "$f"
    done
    cd "$PROJECT_ROOT"
  fi

  # Build
  nix build -f nix/test-vm.nix -L "$@"
}

case "${1:-}" in
build-test-vm)
  shift
  build-test-vm "$@"
  ;;
*)
  echo "Usage: nix/utils.sh build-test-vm"
  exit 1
  ;;
esac
