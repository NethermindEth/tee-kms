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

from guardian_cli.utils import load_config, remote_execute
from guardian_cli.utils.vm import build_vm_image, launch_vm
from guardian_cli.tui import startup_tui, wait_for_user_exit
from guardian_cli.utils.vm_monitor import VMMonitor, VMStatus, VMState

logger = logging.getLogger("guardian.integration_tests")

# Constants for test VMs
TEST_VM_IPS = [f"192.168.122.{20 + i}" for i in range(5)]
TEST_VM_MACS = [f"52:54:00:12:34:{20 + i:02x}" for i in range(5)]
TEST_VM_CIDS = [20 + i for i in range(5)]
HEALTH_PORT = 8443  # Port where attestation-service health endpoint is exposed


# Tab configuration template for integration tests (includes VM SSH tabs for Cluster 0)


def get_integration_tests_tab_conf(workspace: str):
    """Generate tab configuration with workspace path from config."""
    tab_config = [
        {"name": "Guardian", "is_main": True, "default_mode": "scroll"},
        {
            "name": "Host-Docker",
            "command": "guardian",
            "args": ["ssh-host", "-i", "docker compose up --build", "-w", f"{workspace}/tests"],
            "default_mode": "normal",
        },
    ]

    for vm_index in range(5):
        tab_config.append(
            {
                "name": f"VM-{vm_index + 1}",
                "command": "guardian",
                "args": ["ssh", "-t", f"{vm_index + 20}", "-i", "hl -F -P --tail 1000 /var/log/guardian.log"],
                "default_mode": "scroll",
            }
        )

    return tab_config


class TestMetrics:
    """Metrics tracking for integration tests with VMMonitor."""

    def __init__(self, monitor: VMMonitor):
        self.monitor = monitor

    def to_metrics_list(self):
        """Convert VM states to table format with Term and Size columns."""
        # Map status to compact icon
        status_icons = {
            VMStatus.BOOTSTRAPPING: "[yellow]◐[/yellow]",
            VMStatus.LEARNER: "[yellow]◑[/yellow]",
            VMStatus.CANDIDATE: "[cyan]◎[/cyan]",
            VMStatus.FOLLOWER: "[green]●[/green]",
            VMStatus.LEADER: "[green bold]★[/green bold]",
            VMStatus.SSH_ONLINE: "[green]●[/green]",
            VMStatus.INVALID: "[red]✗[/red]",
            VMStatus.OFFLINE: "[yellow]⚠[/yellow]",
            VMStatus.STOPPED: "[dim]○[/dim]",
        }

        # Detect term and cluster_size anomalies for color coding
        terms = [vm.term for vm in self.monitor.vms if vm.term is not None]
        sizes = [vm.cluster_size for vm in self.monitor.vms if vm.cluster_size is not None]

        # Calculate anomaly thresholds
        has_term_divergence = False
        has_size_mismatch = False
        if terms:
            max_term = max(terms)
            min_term = min(terms)
            has_term_divergence = (max_term - min_term) > 5
        if sizes:
            has_size_mismatch = len(set(sizes)) > 1

        lines = []

        for vm in self.monitor.vms[:5]:  # Max 5 VMs
            icon = status_icons.get(vm.status, "[dim]?[/dim]")
            node_state = (vm.node_state or "unknown").upper()

            # Format term as T{num} with color coding
            if vm.term is not None:
                term_str = f"T{vm.term}"
                if has_term_divergence and terms and vm.term > (sum(terms) / len(terms) + 10):
                    term_str = f"[yellow]{term_str}[/yellow]"
            else:
                term_str = "[dim]T-[/dim]"

            # Format cluster size as {num}P with color coding
            if vm.cluster_size is not None:
                size_str = f"{vm.cluster_size}P"
                if has_size_mismatch:
                    size_str = f"[yellow]{size_str}[/yellow]"
            else:
                size_str = "[dim]-P[/dim]"

            # Build the line: Icon VM-ID IP Status Term Size
            lines.append(f"{icon} {vm.vm_id:<5} {vm.ip:<15} {node_state:<11} {term_str:<6} {size_str:<4}")

        # Pad to 5 lines
        return lines + [""] * (5 - len(lines))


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


def main(launch_tui=True, test_name=None):
    """Main entry point for integration tests command.

    Args:
        launch_tui: If True, launch TUI with status renderer and tab manager
        test_name: If provided, run only tests matching this pattern (pytest -k)
    """
    logger.info("=" * 60)
    logger.info("Guardian Integration Tests")
    logger.info("=" * 60)
    logger.info("")

    config = load_config()
    workspace = config["paths"]["workspace"]

    # Create VM states for monitoring
    vm_states = [
        VMState(vm_id=f"VM-{i + 1}", ip=TEST_VM_IPS[i], health_url=f"http://{TEST_VM_IPS[i]}:{HEALTH_PORT}/health")
        for i in range(5)
    ]

    # Initialize VM monitor
    monitor = VMMonitor(vm_states, check_interval=2.0, health_timeout=5)
    monitor.start()

    # Create metrics tracker
    metrics = TestMetrics(monitor)

    # Setup TUI or dummy progress
    if launch_tui:
        tab_conf = get_integration_tests_tab_conf(workspace)
        tab_manager, progress = startup_tui("Guardian Integration Tests", tab_conf, metrics)
    else:
        from rich.progress import Progress

        progress = Progress(disable=True)
        tab_manager = None

    try:
        build_vm_image(
            config,
            local_path=str(Path(__file__).parent.parent.parent),
            remote_path=workspace,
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

        # Extract TDX measurements
        logger.info("🔬 Extracting TDX measurements from boot image...")

        from guardian_cli.utils.measurements import extract_measurements_with_cache, generate_registry_yaml

        try:
            measurements = extract_measurements_with_cache(
                config=config,
                boot_image_path=f"{workspace}/test-vm-result/boot.img",
                extract_script_path=f"{workspace}/test-vm-result/extract-tdx-measurements",
                workspace_path=workspace,
                force_extract=False,  # Use cache if available
            )

            logger.info(f"✅ Measurements: rtmr0={measurements['rtmr0'][:16]}...")

        except Exception as e:
            logger.error(f"❌ Failed to extract measurements: {e}")
            logger.error("TDX hardware is required for integration tests.")
            logger.error("Make sure you're running on a TDX-capable host.")
            return 1

        # Generate registry config with real measurements
        logger.info("📝 Generating measurement registry config...")

        registry_yaml = generate_registry_yaml(
            measurements=measurements,
            bootstrap_ips=[f"192.168.122.{20 + i}" for i in range(5)],
            namespace="guardian",
            description=f"Integration test build",
        )

        # Write registry.yaml to remote host
        registry_path = f"{workspace}/tests/measurement-registry/registry.yaml"
        remote_execute(
            config, f"cat > {registry_path} << 'EOF'\n{registry_yaml}\nEOF", streaming=False, raise_on_nonzero=True
        )
        logger.info("✅ Registry config generated with real measurements")

        # Cleanup existing test VMs before launching new ones (skip in single-test mode)
        if not test_name:
            logger.info("🧹 Cleaning up existing test VMs...")
            remote_execute(config, "pkill -9 -f 'guardian-test-vm'", streaming=False, raise_on_nonzero=False)

            # Wait for all VMs to be confirmed stopped
            for vm_state in vm_states:
                try:
                    monitor.wait_for_status(vm_state, VMStatus.STOPPED, timeout=10)
                except:
                    pass  # Already stopped, or never existed
        else:
            logger.info("⏭️  Skipping VM cleanup (single-test mode)")

        # Setup Docker Compose with updated registry
        if launch_tui and tab_manager:
            # Spawn Docker tab NOW (after VM build, non-blocking, in background)
            logger.info("📦 Spawning Docker Compose tab (Tab 2) in background...")
            tab_manager.spawn_tab(2, focus=False)  # Spawn without switching focus
            logger.info("   (VMs will launch immediately without waiting for Docker)")
        else:
            # Non-TUI: run detached with --build to pick up registry changes
            logger.info("📦 Starting Docker Compose stack (detached mode)...")
            setup_task = progress.add_task("Setup Docker services", total=None)
            remote_execute(
                config,
                f"cd {workspace}/tests && docker compose up --build -d",
                streaming=True,
            )
            progress.update(setup_task, completed=1)
            logger.info("✅ Docker services started with real measurements")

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
                    name=f"guardian-test-vm-{20 + vm_index}",  # Use IP octet (20-24) for consistency
                    mac=TEST_VM_MACS[vm_index],
                    ip=TEST_VM_IPS[vm_index],
                    cid=TEST_VM_CIDS[vm_index],
                    bios_path=f"{workspace}/test-vm-result/OVMF_DEBUG.fd",
                    disk_path=f"{workspace}/test-vm-result/boot.img",
                )

                # Wait for VM to reach operational state (LEADER, FOLLOWER, or CANDIDATE)
                monitor.wait_for_status(vm_state, (VMStatus.LEADER, VMStatus.FOLLOWER, VMStatus.CANDIDATE), timeout=120)

                progress.update(launch_vm_task, completed=100)
                return vm_index, True, None

            except Exception as e:
                vm_state.status = VMStatus.INVALID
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

        # Auto-spawn VM log tabs in single-test mode
        if test_name and launch_tui and tab_manager:
            tab_manager.spawn_multiple_tabs([3, 4, 5, 6, 7])

        task_id = progress.add_task("Run integration tests", total=None)
        logger.info("\n🧪 Running integration tests...")

        # Run pytest LOCALLY (not on remote host)
        pytest_cmd = [
            "pytest",
            "-n",
            "1",
            "--dist=loadscope",
            "-v",
            "--tb=short",
        ]

        # Add test filter if specified
        if test_name:
            # Hybrid approach: support both exact pytest paths and test names
            if "::" in test_name or test_name.endswith(".py"):
                # Full or partial pytest path provided (e.g., test_file.py::test_name or test_file.py)
                # Prepend tests/integration/ to create the full path
                test_path = f"tests/integration/{test_name}"
                pytest_cmd.append(test_path)
                logger.info(f"📍 Running specific test: {test_path}")
            else:
                # Simple test name provided - use -k for flexibility across multiple test files
                # Note: -k does substring matching, so be specific with test names
                pytest_cmd.extend(["tests/integration", "-k", test_name])
                logger.info(f"📍 Filtering tests with pattern: {test_name}")
        else:
            # No filter - run all integration tests
            pytest_cmd.append("tests/integration")

        logger.info(f"Running: {' '.join(pytest_cmd)}")
        logger.info("")

        try:
            result = subprocess.run(
                pytest_cmd,
                cwd=str(Path(__file__).parent.parent.parent),
            )
            exit_code = result.returncode

            if exit_code == 0:
                logger.info("\n✅ Integration tests passed")
            else:
                logger.info(f"\n❌ Integration tests failed (exit code: {exit_code})")
        except Exception as e:
            logger.error(f"\n❌ Failed to run integration tests: {e}")
            exit_code = 1

        progress.update(task_id, completed=1, total=1)

        # Wait for user (only in TUI mode)
        if launch_tui:
            wait_for_user_exit()

    finally:
        monitor.stop()

    return exit_code


if __name__ == "__main__":
    # Called from launch_zellij() with TUI enabled
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--test", default=None, help="Run specific test(s) matching pattern")
    args = parser.parse_args()
    sys.exit(main(launch_tui=True, test_name=args.test))
