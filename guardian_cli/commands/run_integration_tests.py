#!/usr/bin/env python3
"""
Integration tests command for Guardian TUI.
Launches 5 test VMs on bridge network, rebuilds test-vm.nix, and runs integration tests.
"""

import asyncio
import sys
import time
from pathlib import Path

# Add parent directory to path
parent_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(parent_dir))

from guardian_cli.utils import load_config, remote_execute, sync_nixos_to_remote
from guardian_cli.vm import build_vm_image, launch_vm, kill_all_vms, wait_for_vm_ready
from guardian_cli.utils.status_renderer import guardian_tui

# Constants for test VMs
TEST_VM_IPS = [f"192.168.122.{20 + i}" for i in range(5)]
TEST_VM_MACS = [f"52:54:00:12:34:{20 + i:02x}" for i in range(5)]
TEST_VM_CIDS = [20 + i for i in range(5)]


class TestMetrics:
    """Metrics tracking for integration tests."""

    def __init__(self):
        self.build_status = "pending"
        self.cluster_ready = 0
        self.tests_passed = 0
        self.tests_failed = 0

    def to_metrics_list(self):
        """Convert state to metrics display format."""
        metrics = []

        if self.build_status == "building":
            metrics.append("[yellow]◐ Building test-vm.nix[/yellow]")
        elif self.build_status == "complete":
            metrics.append("[green]● Build Complete[/green]")
        elif self.build_status == "failed":
            metrics.append("[red]✗ Build Failed[/red]")
        else:
            metrics.append("[dim]○ Build Pending[/dim]")

        if self.cluster_ready > 0:
            metrics.append(f"[green]● {self.cluster_ready}/5 VMs Ready[/green]")
        else:
            metrics.append("[dim]○ Cluster Not Launched[/dim]")

        if self.tests_passed > 0 or self.tests_failed > 0:
            metrics.append(f"[green]✓ {self.tests_passed}[/green] [red]✗ {self.tests_failed}[/red] tests")

        return metrics

def main():
    """Main entry point for integration tests command."""
    print("=" * 60)
    print("Guardian Integration Tests")
    print("=" * 60)
    print()

    config = load_config()
    metrics = TestMetrics()

    # Setup tabs configuration
    tabs_config = [
        {"name": "Guardian", "tab_index": 1, "command": "echo", "args": ["Integration Test Process"], "is_main": True}
    ]

    # Add VM tabs
    remote = config["remote"]
    for i in range(5):
        vm_ip = TEST_VM_IPS[i]
        vm_name = f"VM-{i + 1}"

        # SSH command that tails the attestation service log
        ssh_cmd_parts = [
            "ssh",
            "-i",
            remote["ssh_key"],
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            f"ProxyJump={remote['username']}@{remote['host']}",
            f"root@{vm_ip}",
            "tail -f /tmp/attestation-service.log 2>/dev/null || echo 'Log not available yet. Press Ctrl+C and run commands manually.'",
        ]

        tabs_config.append(
            {"name": vm_name, "tab_index": i + 2, "command": "sh", "args": ["-c", " ".join(ssh_cmd_parts)]}
        )

    with guardian_tui("Guardian Integration Tests", tabs_config, metrics) as (pane_manager, progress):
        sync_and_build_task = progress.add_task("Sync Latest & Build VM Images", total=None)
        build_vm_image(
            config,
            local_path=Path(__file__).parent.parent.parent,
            remote_path="~/guardian-workspace",
            build_cmd="nix build .#hydraJobs.test-vm.all -L -o test-vm-result",
            rsync_includes=["crates/***", "releases/***", "", "Cargo.*", "flake.*"],
            rsync_excludes=["*"],
            progress=progress,
        )
        progress.update(sync_and_build_task, completed=1)


        async def _launch_vm(vm_index: int):
            print(f"Launching VM-{vm_index + 1} ({TEST_VM_IPS[vm_index]})...")
            lauch_vm_task = progress.add_task(f"Launch VM-{vm_index + 1}", total=None)

            launch_vm(
                config,
                name=f"guardian-test-vm-{vm_index}",
                ip=TEST_VM_IPS[vm_index],
                mac=TEST_VM_MACS[vm_index],
                cid=TEST_VM_CIDS[vm_index],
                disk_path="~/guardian-workspace/releases/test-vm-result/boot.img",
                bios_path="~/guardian-workspace/releases/test-vm-result/OVMF_DEBUG.fd",
                tdx=True,
            )

        # Launch all 5 vms concurrently
        asyncio.gather(*[_launch_vm(i) for i in range(5)])

        # Task 5: Run integration tests
        task_id = progress.add_task("Run integration tests", total=None)

        if run_integration_tests(config, metrics):
            print("\n✅ Integration tests passed")
            exit_code = 0
        else:
            print("\n❌ Integration tests failed")
             exit_code = 1

        progress.update(task_id, completed=1, total=1)

        # Keep running so user can switch to VM tabs
        print("\n" + "=" * 60)
        print("Tests complete. Switch to VM tabs to inspect logs:")
        print("  Ctrl+2 = VM-1, Ctrl+3 = VM-2, etc.")
        print("  Press Ctrl+C in VM tab to stop tail and run commands")
        print("=" * 60)

        return exit_code


if __name__ == "__main__":
    sys.exit(main())
