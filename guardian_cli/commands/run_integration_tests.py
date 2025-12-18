#!/usr/bin/env python3
"""
Integration tests command for Guardian TUI.
Launches 5 test VMs on bridge network, rebuilds test-vm.nix, and runs integration tests.
"""

import subprocess
import sys
import time
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# Add parent directory to path
parent_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(parent_dir))

from guardian_cli.utils import load_config, remote_execute, ensure_ssh_connection
from guardian_cli.utils.vm import build_vm_image, launch_vm
from guardian_cli.tui import startup_tui, wait_for_user_exit
from guardian_cli.utils.vm_monitor import VMMonitor, VMStatus, VMState

logger = logging.getLogger("guardian.integration_tests")

# Constants for test VMs
TEST_VM_IPS = [f"192.168.122.{20 + i}" for i in range(5)]
TEST_VM_MACS = [f"52:54:00:12:34:{20 + i:02x}" for i in range(5)]
TEST_VM_CIDS = [20 + i for i in range(5)]
HEALTH_PORT = 8443  # Port where attestation-service health endpoint is exposed

# Tab configuration for integration tests
INTEGRATION_TESTS_TAB_CONF = [
    {"name": "Guardian", "is_main": True},
    {
        "name": "Host-Docker",
        "command": "guardian",
        "args": ["ssh-host", "-i", "docker compose up --build", "-w", "~/guardian-workspace/tests"],
    },
    {
        "name": "VM-1",
        "command": "guardian",
        "args": ["ssh", "-t", "20", "-i", "journalctl -f"],
    },
]


class TestMetrics:
    """Metrics tracking for integration tests with VMMonitor."""

    def __init__(self, monitor: VMMonitor):
        self.monitor = monitor

    def to_metrics_list(self):
        """Convert VM states to tight 5-line table format."""
        lines = []

        for vm in self.monitor.vms[:5]:  # Max 5 VMs
            # Status indicator based on VMStatus enum
            if vm.status == VMStatus.BOOTING:
                status = "[yellow]◐[/yellow]"
            elif vm.status == VMStatus.READY:
                status = "[green]●[/green]"
            elif vm.status == VMStatus.KILLED:
                status = "[red]✗[/red]"
            elif vm.status == VMStatus.STOPPED:
                status = "[dim]○[/dim]"
            else:
                status = "[dim]?[/dim]"

            # Get actual health status string from VM
            health_status = vm.health_status or "unknown"

            # Color and icon based on health status
            if health_status == "healthy":
                health_color = "green"
                health_icon = "✓"
            elif health_status == "offline":
                health_color = "dim"
                health_icon = "○"
            elif health_status in ("verifying", "syncing", "leader", "follower"):
                health_color = "yellow"
                health_icon = "◐"
            else:
                health_color = "dim"
                health_icon = "?"

            # Build row: VM-ID  Status  IP  Health
            parts = [
                status,
                f"{vm.vm_id:6}",
                f"{vm.ip:15}",
                f"[{health_color}]{health_icon} {health_status.upper()}[/]",
            ]
            lines.append(" ".join(parts))

        # Pad to 5 lines
        while len(lines) < 5:
            lines.append("")

        return lines


def wait_for_docker_healthy(config, progress, timeout=120):
    """
    Wait for Docker Compose services to be healthy.

    Polls measurement-registry health endpoint on remote host.

    Args:
        config: Guardian configuration
        progress: Rich Progress object
        timeout: Maximum wait time in seconds
    """
    from guardian_cli.utils import SSHResult

    task = progress.add_task("Waiting for Docker services...", total=None)
    start_time = time.time()

    while time.time() - start_time < timeout:
        try:
            result = remote_execute(config, "curl -sf http://localhost:9000/health", streaming=False)
            # Type narrowing: streaming=False returns SSHResult
            assert isinstance(result, SSHResult)
            if result.returncode == 0:
                progress.update(task, completed=1)
                return
        except:
            pass
        time.sleep(2)

    progress.update(task, completed=1)
    raise Exception(f"Docker services failed to become healthy within {timeout}s")


def main(launch_tui=True):
    """Main entry point for integration tests command.

    Args:
        launch_tui: If True, launch TUI with status renderer and tab manager
    """
    logger.info("=" * 60)
    logger.info("Guardian Integration Tests")
    logger.info("=" * 60)
    logger.info("")

    config = load_config()
    ensure_ssh_connection(config)

    # Create VM states for monitoring
    vm_states = []
    for i in range(5):
        vm_states.append(
            VMState(
                vm_id=f"VM-{i + 1}",
                ip=TEST_VM_IPS[i],
                process_pattern=f"guardian-test-vm-{i}",
                ssh_port=None,  # No SSH check for test VMs
                health_url=f"http://{TEST_VM_IPS[i]}:{HEALTH_PORT}/health",
            )
        )

    # Initialize VM monitor
    monitor = VMMonitor(config, vm_states, check_interval=2.0, health_timeout=5)
    monitor.start()

    # Create metrics tracker
    metrics = TestMetrics(monitor)

    # Setup TUI or dummy progress
    if launch_tui:
        tab_manager, progress = startup_tui("Guardian Integration Tests", INTEGRATION_TESTS_TAB_CONF, metrics)
    else:
        from rich.progress import Progress

        progress = Progress(disable=True)
        tab_manager = None

    try:
        build_vm_image(
            config,
            local_path=str(Path(__file__).parent.parent.parent),
            remote_path="~/guardian-workspace",
            build_cmd="nix build .#hydraJobs.test-vm.all -L -o test-vm-result",
            rsync_includes=[
                "crates/***",
                "releases/***",
                "tests/***",
                "pyproject.toml",
                "uv.lock",
                "Cargo.*",
                "flake.*",
            ],
            rsync_excludes=["*"],
            progress=progress,
        )

        # Cleanup existing test VMs before launching new ones
        logger.info("🧹 Cleaning up existing test VMs...")
        remote_execute(config, "pkill -9 -f 'guardian-test-vm'", streaming=False, raise_on_nonzero=False)

        # Wait for all VMs to be confirmed stopped
        for vm_state in vm_states:
            try:
                monitor.wait_for_status(vm_state, VMStatus.STOPPED, timeout=10)
            except:
                pass  # Already stopped, or never existed

        # Setup Docker Compose
        if launch_tui and tab_manager:
            # Spawn Docker tab NOW (after VM build, non-blocking, in background)
            logger.info("📦 Spawning Docker Compose tab (Tab 2) in background...")
            tab_manager.spawn_tab(2, focus=False)  # Spawn without switching focus
            logger.info("   (VMs will launch immediately without waiting for Docker)")
        else:
            # Non-TUI: run detached
            logger.info("📦 Starting Docker Compose stack (detached mode)...")
            setup_task = progress.add_task("Setup Docker services", total=None)
            remote_execute(
                config,
                "cd ~/guardian-workspace/tests && docker compose up --build -d",
                streaming=True,
            )
            progress.update(setup_task, completed=1)
            logger.info("✅ Docker services started")

        def _launch_vm(vm_index: int):
            """Launch a single VM (runs in thread pool)."""
            vm_name = f"VM-{vm_index + 1}"
            vm_state = monitor.vms[vm_index]

            # Create progress task
            launch_vm_task = progress.add_task(f"Launch {vm_name}", total=100)

            try:
                # Launch the VM (monitor will detect it booting)
                launch_vm(
                    config,
                    name=f"guardian-test-vm-{vm_index}",
                    mac=TEST_VM_MACS[vm_index],
                    ip=TEST_VM_IPS[vm_index],
                    cid=TEST_VM_CIDS[vm_index],
                    bios_path="~/guardian-workspace/test-vm-result/OVMF_DEBUG.fd",
                    disk_path="~/guardian-workspace/test-vm-result/boot.img",
                )

                # Wait for VM to be fully healthy (monitor handles SSH + health checks)
                monitor.wait_for_status(vm_state, VMStatus.READY, timeout=120)

                progress.update(launch_vm_task, completed=100)
                return vm_index, True, None

            except Exception as e:
                vm_state.status = VMStatus.KILLED
                vm_state.error_message = str(e)
                progress.update(launch_vm_task, completed=100)
                return vm_index, False, str(e)

        # Launch all 5 VMs concurrently using ThreadPoolExecutor
        logger.info("🚀 Launching 5 test VMs concurrently...")

        failed_vms = []
        with ThreadPoolExecutor(max_workers=5) as executor:
            # Submit all VM launch tasks
            futures = [executor.submit(_launch_vm, i) for i in range(5)]

            # Process results as they complete
            for future in as_completed(futures):
                vm_index, success, error = future.result()
                vm_name = f"VM-{vm_index + 1}"
                vm_ip = TEST_VM_IPS[vm_index]

                if success:
                    logger.info(f"✅ {vm_name} online ({vm_ip})")
                else:
                    logger.info(f"❌ {vm_name} failed: {error}")
                    failed_vms.append((vm_name, error))

        # Check if any VMs failed
        if failed_vms:
            logger.info("\n⚠️  Some VMs failed to launch:")
            for vm_name, error in failed_vms:
                logger.info(f"  - {vm_name}: {error}")
            logger.info("\nContinuing with available VMs...")
        else:
            logger.info("\n✅ All 5 test VMs are online and ready")

        # Run integration tests (placeholder)
        task_id = progress.add_task("Run integration tests", total=None)
        logger.info("\n✅ Integration tests complete (placeholder)")
        exit_code = 0
        progress.update(task_id, completed=1, total=1)

        # Wait for user (only in TUI mode)
        if launch_tui:
            wait_for_user_exit()

    finally:
        monitor.stop()

    return exit_code


if __name__ == "__main__":
    # Called from launch_zellij() with TUI enabled
    sys.exit(main(launch_tui=True))
