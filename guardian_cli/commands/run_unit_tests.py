#!/usr/bin/env python3
"""
Unit tests command for Guardian TUI.
Runs cargo test in guest VM with progress tracking and background status rendering.
"""

import sys
from pathlib import Path

# Add parent directory to path
parent_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(parent_dir))

from guardian_cli.utils import load_config, sync_to_guest_vm, remote_execute
from guardian_cli.vm import check_vm_status, build_vm_image, launch_vm, wait_for_vm_ready
from guardian_cli.utils.status_renderer import guardian_tui


class TestMetrics:
    """Metrics tracking for unit tests."""

    def __init__(self):
        self.vm_status = "unknown"
        self.tests_passed = 0
        self.tests_failed = 0

    def to_metrics_list(self):
        """Convert state to metrics display format."""
        metrics = []

        if self.vm_status == "launching":
            metrics.append("[yellow]◐ VM Launching[/yellow]")
        elif self.vm_status == "ready":
            metrics.append("[green]● VM Ready[/green]")
        elif self.vm_status == "not-ready":
            metrics.append("[red]✗ VM Not Ready[/red]")
        else:
            metrics.append("[dim]○ VM Status Unknown[/dim]")

        if self.tests_passed > 0 or self.tests_failed > 0:
            metrics.append(f"[green]✓ {self.tests_passed}[/green] [red]✗ {self.tests_failed}[/red] tests")

        return metrics


def main():
    """Main entry point for unit tests command."""
    print("\nGuardian Unit Tests")
    print("=" * 40)

    config = load_config()
    metrics = TestMetrics()

    # Setup tabs configuration
    tabs_config = [
        {"name": "Guardian", "tab_index": 1, "is_main": True},
        {"name": "VM-SSH", "tab_index": 2, "command": "guardian", "args": ["ssh"]},
    ]

    with guardian_tui("Guardian Unit Tests", tabs_config, metrics) as (pane_manager, progress):
        print("\n🔍 Checking guest VM status...")
        vm_status = check_vm_status(config, target_ip="192.168.122.10")

        if vm_status != "running":
            print("🚀 Guest VM not ready, Syncing VM Config & Building Image...")
            metrics.vm_status = "launching"

            build_vm_image(
                config,
                local_path=str(Path(__file__).parent.parent.parent / "nixos-tdx"),
                remote_path="~/nixos-tdx",
                build_cmd="nix build -f guest-vm.nix -L -o guest-vm-result 2>&1",
                rsync_excludes=["logs/", "*.qcow2", "*result*"],
                progress=progress,
            )

            print("Guest VM Built, launching...")
            vm_launch_task = progress.add_task("Launching Guest VM", total=100, completed=0)
            launch_vm(
                config,
                name="guardian-dev-vm-0",
                ip="192.168.122.10",
                mac="52:54:00:12:34:0a",
                cid=10,
                bios_path="~/nixos-tdx/guest-vm-result/OVMF_DEBUG.fd",
                disk_path="~/nixos-tdx/guest-vm-result/boot.img",
            )
            wait_for_vm_ready(config, target_ip="192.168.122.10", timeout=120)
            progress.update(vm_launch_task, completed=100)
            metrics.vm_status = "ready"

        else:
            print("✅ Guest VM already running")
            metrics.vm_status = "ready"

        print("Syncing Cargo Files to Guest VM...")
        cargo_sync_task = progress.add_task("Syncing Cargo Files", total=100, completed=0)
        sync_to_guest_vm()
        progress.update(cargo_sync_task, completed=100)

        # Check if direnv is allowed, cache exists, and flake files haven't changed
        cache_check = remote_execute(
            config,
            "cd /workspace && "
            'direnv status 2>&1 | grep -q "Found RC allowed 0" && '
            "CACHE=$(ls -t .direnv/flake-profile-*.rc 2>/dev/null | head -1) && "
            '[ -n "$CACHE" ] && '
            '[ ! flake.nix -nt "$CACHE" ] && '
            '[ ! flake.lock -nt "$CACHE" ] && '
            "echo ready || echo needs-setup",
            streaming=False,
            target="192.168.122.10",
        )
        needs_setup = getattr(cache_check, "stdout", "").strip() != "ready"

        if needs_setup:
            print("\n🔄 Building dev environment...")
            dev_env_task = progress.add_task("Building Dev Environment", total=100, completed=0)
            remote_execute(config, "cd /workspace && direnv allow && direnv exec . true", target="192.168.122.10")
            progress.update(dev_env_task, completed=100)
            print("✅ Dev environment ready\n")

        print("🧪 Running cargo test in guest VM...")
        test_task = progress.add_task("Running Tests", total=100, completed=0)
        remote_execute(
            config,
            'cd /workspace && source "$(ls -t .direnv/flake-profile-*.rc | head -1)" >/dev/null 2>&1 && cargo test',
            target="192.168.122.10",
        )
        progress.update(test_task, completed=100)


if __name__ == "__main__":
    main()
