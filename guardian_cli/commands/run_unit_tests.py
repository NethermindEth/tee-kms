#!/usr/bin/env python3
"""
Unit tests command for Guardian TUI.
Runs cargo test in guest VM with progress tracking and background status rendering.
"""

import sys
import time
from pathlib import Path

# Add parent directory to path
parent_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(parent_dir))

from guardian_cli.utils.pane_manager import PaneManager
from guardian_cli.utils import load_config, sync_to_guest_vm, guest_execute, remote_execute, sync_nixos_tdx_to_remote
from guardian_cli.vm import is_vm_running_and_ready, launch_tdx_vm, wait_for_vm_ready, setup_trust_authority_config
from guardian_cli.utils.status_renderer import ConciseTimeElapsedColumn, start_background_renderer
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn


# Global state for unit tests
progress = None
stop_renderer = None
pane_manager = None  # type: PaneManager | None
metrics = {"vm_status": "unknown", "tests_passed": 0, "tests_failed": 0}


def build_metrics_content():
    """Build metrics content specific to unit tests."""
    return [
        f"VM Status: [cyan]{metrics['vm_status']}[/cyan]",
        f"Tests Passed: [green]{metrics['tests_passed']}[/green]",
        f"Tests Failed: [red]{metrics['tests_failed']}[/red]",
    ]


def ensure_guest_vm_running(config):
    """Ensure guest VM is running and ready."""
    global metrics
    metrics["vm_status"] = "launching"

    print("Syncing nixos-tdx to remote host...")
    sync_nixos_tdx_to_remote(config)

    print("Building guest VM image...")
    print("Running nix build (this may take a while)")

    build_failed = False
    for line in remote_execute(  # type: ignore
        config,
        "cd ~/nixos-tdx && nix build -f guest-vm.nix -L -o guest-vm-result 2>&1",
        streaming=True,
    ):
        if line and "error:" in line.lower():
            build_failed = True
            print(line)
        elif line and not line.startswith(("copying path", "Warning:")):
            print(line)

    if build_failed:
        raise Exception("Nix build failed")

    print("✅ Guest VM image built")

    print("Launching guest VM...")
    success, msg = launch_tdx_vm(config)
    if not success:
        raise Exception(msg)

    vm_was_launched = "launched" in msg.lower()
    print(f"✅ {msg}")

    print("Waiting for guest VM SSH...")
    wait_for_vm_ready(config, timeout=60)
    print("✅ Guest VM ready")

    if vm_was_launched:
        print("Configuring Trust Authority...")
        setup_trust_authority_config(config)

    metrics["vm_status"] = "ready"


def main():
    """Main entry point for unit tests command."""
    global progress, stop_renderer, pane_manager, metrics

    # Initialize pane manager (tab manager)
    pane_manager = PaneManager()
    pane_manager.register_tab("Guardian", tab_index=1, is_main=True)
    pane_manager.register_tab("VM-SSH", tab_index=2, command="guardian", args=["ssh"])
    pane_manager.register_tab(
        "Integration", tab_index=3, command="python3", args=["-m", "guardian_cli.commands.run_integration_tests"]
    )

    # Start control server for tab switching
    pane_manager.start_control_server()

    # Initialize Progress object (persistent) with Expand to pad to full width
    progress = Progress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(bar_width=None),
        SpinnerColumn(spinner_name="dots"),
        ConciseTimeElapsedColumn(),
        expand=True,
    )

    # Start background renderer
    stop_renderer, _ = start_background_renderer(
        title="Guardian Unit Tests",
        pane_manager=pane_manager,
        progress_obj=progress,
        metrics_callback=build_metrics_content,
    )

    print("Guardian Unit Tests")
    print("=" * 40 + "\n")

    config = load_config()

    try:
        # Step 1: Check Guest VM Connectivity
        vm_check_task = progress.add_task("Check Guest VM Connectivity", total=100, completed=0)
        print("Checking guest VM status...")

        if not is_vm_running_and_ready(config):
            print("Guest VM not ready, launching...")
            metrics["vm_status"] = "launching"

            # Mark VM check as complete (we know VM needs launching)
            progress.update(vm_check_task, completed=100)

            # Add nixos sync task
            nixos_sync_task = progress.add_task("Syncing NixOS config", total=100, completed=0)
            ensure_guest_vm_running(config)
            progress.update(nixos_sync_task, completed=100)
        else:
            print("✅ Guest VM already running")
            metrics["vm_status"] = "ready"
            progress.update(vm_check_task, completed=100)

        # Step 2: Sync Cargo Files
        cargo_sync_task = progress.add_task("Syncing Cargo Files", total=100, completed=0)
        print("\nSyncing code to guest VM...")
        if not sync_to_guest_vm():
            print("❌ Failed to sync code")
            progress.update(cargo_sync_task, completed=100)
            return 1

        progress.update(cargo_sync_task, completed=100)

        # Step 3: Run Tests
        test_task = progress.add_task("Running Tests", total=100, completed=0)
        print("\nRunning cargo test in guest VM...")
        print("-" * 40)
        progress.update(test_task, completed=10)

        test_output = []
        for line in guest_execute(config, "cd /workspace && cargo test", streaming=True):  # type: ignore
            print(line)
            test_output.append(line)
            # Update progress incrementally during test execution
            if progress.tasks[test_task].completed < 90:
                progress.update(test_task, advance=0.5)

        # Parse test results
        full_output = "\n".join(test_output)
        if "test result: ok" in full_output or "test result: FAILED" in full_output:
            import re

            match = re.search(r"(\d+) passed.*?(\d+) failed", full_output)
            if match:
                passed = int(match.group(1))
                failed = int(match.group(2))
                metrics["tests_passed"] = passed
                metrics["tests_failed"] = failed

        # Mark tests complete
        progress.update(test_task, completed=100)

        if "test result: ok" in full_output:
            print("\n✅ Unit tests passed")
            exit_code = 0
        else:
            print("\n❌ Unit tests failed")
            exit_code = 1

        # Keep running so user can see output
        print("\nPress Ctrl+2 to switch to VM-SSH, or Ctrl+C to exit")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass

        return exit_code

    except Exception as e:
        print(f"\n❌ Error: {e}")
        metrics["vm_status"] = "not-ready"

        print("\nPress Ctrl+C to exit")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass

        return 1
    finally:
        if stop_renderer:
            stop_renderer()


if __name__ == "__main__":
    sys.exit(main())
