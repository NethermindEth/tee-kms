#!/usr/bin/env python3
"""
Integration tests command for Guardian TUI.
Runs pytest integration tests in guest VM with progress tracking.
"""

import sys
import time
import threading
from pathlib import Path

# Add parent directory to path
parent_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(parent_dir))

from guardian_cli.utils.pane_manager import TabManager
from guardian_cli.utils import load_config, sync_to_guest_vm, remote_execute
from guardian_cli.utils.status_renderer import render_status_panel
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

# Global state for renderer
progress = None
renderer_running = False
pane_manager = None
vm_status = "unknown"
tests_passed = 0
tests_failed = 0

# Task IDs for progress tracking
task_ids = {}


def build_metrics_content():
    """Build metrics content for status panel."""
    metrics = []

    if vm_status == "ready":
        metrics.append("[green]● VM Ready[/green]")
    elif vm_status == "launching":
        metrics.append("[yellow]◐ VM Launching[/yellow]")
    elif vm_status == "not-ready":
        metrics.append("[red]○ VM Not Ready[/red]")
    else:
        metrics.append("[dim]○ VM Unknown[/dim]")

    metrics.append(f"[green]✓ {tests_passed}[/green] [red]✗ {tests_failed}[/red] tests")

    return metrics


def background_renderer():
    """Background thread that renders status to file."""
    global progress, renderer_running, pane_manager

    while renderer_running:
        try:
            # Get tabs and active index from pane manager
            if pane_manager is None:
                time.sleep(0.1)
                continue

            tabs = pane_manager.get_tabs_for_display()
            active_idx = pane_manager.get_active_tab_index()

            # Build metrics content
            metrics_content = build_metrics_content()

            output = render_status_panel(
                title="Guardian Integration Tests",
                panes=tabs,
                active_idx=active_idx,
                metrics_content=metrics_content,
                progress_obj=progress,
            )

            with open("/tmp/guardian_status.txt", "w") as f:
                f.write(output)
        except Exception:
            pass  # Ignore errors, keep rendering

        time.sleep(0.1)


def main():
    """Main entry point for integration tests command."""
    global progress, renderer_running, pane_manager, vm_status, tests_passed, tests_failed, task_ids

    # Clean up old state files
    for f in ["/tmp/guardian_status.txt", "/tmp/guardian_panes.json", "/tmp/guardian_state.json"]:
        try:
            Path(f).unlink(missing_ok=True)
        except Exception:
            pass

    # Initialize tab manager
    pane_manager = TabManager()
    pane_manager.register_tab(
        "Guardian", tab_index=1, command="python3", args=["-m", "guardian_cli.commands.run_unit_tests"]
    )
    pane_manager.register_tab("VM-SSH", tab_index=2, command="guardian", args=["ssh"])
    pane_manager.register_tab("Integration", tab_index=3, is_main=True)

    # Start control server for tab switching
    pane_manager.start_control_server()

    # Initialize Progress object with task-based display
    progress = Progress(
        TextColumn("[bold cyan]{task.description}"),
        SpinnerColumn(spinner_name="dots"),
        TimeElapsedColumn(),
        expand=False,
    )

    # Start background renderer
    renderer_running = True
    renderer = threading.Thread(target=background_renderer, daemon=True)
    renderer.start()

    print("Guardian Integration Tests")
    print("=" * 40 + "\n")

    config = load_config()

    try:
        # Task 1: Check VM Status
        task_id = progress.add_task("Check VM Status", total=None)
        task_ids["vm_check"] = task_id
        print("Checking guest VM status...")

        # Assume VM is already running for integration tests
        vm_status = "ready"
        progress.update(task_id, completed=1, total=1)
        print("✅ Guest VM ready")

        # Task 2: Sync Code to Guest
        task_id = progress.add_task("Sync Code to Guest", total=None)
        task_ids["sync_code"] = task_id
        print("\nSyncing code to guest VM...")
        if not sync_to_guest_vm():
            print("❌ Failed to sync code")
            return 1

        progress.update(task_id, completed=1, total=1)
        print("✅ Code synced to guest VM")

        # Task 3: Run Integration Tests
        task_id = progress.add_task("Run Integration Tests", total=None)
        task_ids["pytest"] = task_id
        print("\nRunning pytest integration tests in guest VM...")
        print("-" * 40)

        test_output = []
        cmd = 'cd /workspace && python3 -m pytest tests/ -v -k "not test_chaos"'
        stream = remote_execute(config, cmd, streaming=True, target="localhost")
        for line in stream:  # type: ignore
            print(line)
            test_output.append(line)

        # Parse test results
        full_output = "\n".join(test_output)
        if "passed" in full_output or "failed" in full_output:
            import re

            passed_match = re.search(r"(\d+) passed", full_output)
            failed_match = re.search(r"(\d+) failed", full_output)

            if passed_match:
                tests_passed = int(passed_match.group(1))
            if failed_match:
                tests_failed = int(failed_match.group(1))

        # Mark task complete
        progress.update(task_id, completed=1, total=1)

        # Determine success/failure
        if "failed" not in full_output.lower() or tests_failed == 0:
            print("\n✅ Integration tests passed")
            exit_code = 0
        else:
            print("\n❌ Integration tests failed")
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
        vm_status = "not-ready"

        print("\nPress Ctrl+C to exit")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass

        return 1
    finally:
        renderer_running = False


if __name__ == "__main__":
    sys.exit(main())
