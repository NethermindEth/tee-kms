#!/usr/bin/env python3
"""
Bootstrap tests command for Guardian TUI.
Tests cluster initialization from scratch with fresh VM instances.
"""

import subprocess
import sys
import logging
from pathlib import Path

# Add parent directory to path
parent_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(parent_dir))

from guardian_cli.utils import load_config, remote_execute
from guardian_cli.utils.vm import build_vm_image
from guardian_cli.tui import startup_tui, wait_for_user_exit
from guardian_cli.utils.vm_monitor import VMMonitor, VMStatus, VMState

logger = logging.getLogger("guardian.bootstrap_tests")

# Bootstrap tests use IPs 20-24 (same as integration but mutually exclusive via serial execution)
BOOTSTRAP_VM_IPS = [f"192.168.122.{20 + i}" for i in range(5)]
BOOTSTRAP_VM_MACS = [f"52:54:00:12:34:{20 + i:02x}" for i in range(5)]
BOOTSTRAP_VM_CIDS = [20 + i for i in range(5)]
HEALTH_PORT = 8443  # Port where attestation-service health endpoint is exposed


def get_bootstrap_tests_tab_conf(workspace: str):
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
    """Metrics tracking for bootstrap tests with VMMonitor."""

    def __init__(self, monitor: VMMonitor):
        self.monitor = monitor
        self.phase = "Initializing..."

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


def main(launch_tui=True, test_name=None):
    """Main entry point for bootstrap tests command.

    Args:
        launch_tui: If True, launch TUI with status renderer and tab manager
        test_name: If provided, run only tests matching this pattern (pytest -k)
    """
    logger.info("=" * 60)
    logger.info("Guardian Bootstrap Tests")
    logger.info("=" * 60)
    logger.info("")

    config = load_config()
    workspace = config["paths"]["workspace"]

    vm_states = [
        VMState(
            vm_id=f"VM-{i + 1}", ip=BOOTSTRAP_VM_IPS[i], health_url=f"http://{BOOTSTRAP_VM_IPS[i]}:{HEALTH_PORT}/health"
        )
        for i in range(5)
    ]

    # Initialize VM monitor
    monitor = VMMonitor(vm_states, check_interval=2.0, health_timeout=5)
    monitor.start()

    # Create metrics tracker
    metrics = TestMetrics(monitor)

    # Setup TUI or dummy progress
    if launch_tui:
        tab_conf = get_bootstrap_tests_tab_conf(workspace)
        tab_manager, progress = startup_tui("Guardian Bootstrap Tests", tab_conf, metrics)
    else:
        from rich.progress import Progress

        progress = Progress(disable=True)
        tab_manager = None

    try:
        # Step 1: Build VM image
        logger.info("📦 Building VM image...")
        metrics.phase = "Building VM image..."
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

        from guardian_cli.utils.measurements import extract_measurements_with_cache, generate_registry_yaml

        measurements = extract_measurements_with_cache(
            config=config,
            boot_image_path=f"{workspace}/test-vm-result/boot.img",
            extract_script_path=f"{workspace}/test-vm-result/extract-tdx-measurements",
            workspace_path=workspace,
            force_extract=False,  # Use cache if available
            progress=progress,
        )

        logger.info(f"✅ Measurements: rtmr0={measurements['rtmr0'][:16]}...")

        # Step 3: Generate registry config with real measurements
        logger.info("📝 Generating measurement registry config...")
        metrics.phase = "Generating registry..."

        registry_yaml = generate_registry_yaml(
            measurements=measurements,
            bootstrap_ips=[f"192.168.122.{20 + i}" for i in range(5)],
            namespace="guardian",
            description=f"Bootstrap test build",
        )

        # Write registry.yaml to remote host
        registry_path = f"{workspace}/tests/measurement-registry/registry.yaml"
        remote_execute(
            config, f"cat > {registry_path} << 'EOF'\n{registry_yaml}\nEOF", streaming=False, raise_on_nonzero=True
        )
        logger.info("✅ Registry config generated with real measurements")

        # Step 4: Cleanup existing test VMs before running tests (skip in single-test mode)
        if not test_name:
            logger.info("🧹 Cleaning up existing test VMs...")
            metrics.phase = "Cleaning up..."
            remote_execute(config, "pkill -9 -f 'guardian-test-vm'", streaming=False, raise_on_nonzero=False)

            # Wait for all VMs to be confirmed stopped
            for vm_state in vm_states:
                try:
                    monitor.wait_for_status(vm_state, VMStatus.STOPPED, timeout=10)
                except:
                    pass  # Already stopped, or never existed
        else:
            logger.info("⏭️  Skipping VM cleanup (single-test mode)")

        # Step 5: Setup Docker Compose with updated registry
        if launch_tui and tab_manager:
            # Spawn Docker tab NOW (after VM build, non-blocking, in background)
            logger.info("Spawning Docker Compose (Tab 2) in background...")
            tab_manager.spawn_tab(2, focus=False)  # Spawn without switching focus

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
            logger.info("Docker services started with latest TDX measurements")

        pytest_cmd = [
            "pytest",
            "-n",
            "1",
            "-v",
            "--tb=short",
            "-m",
            "bootstrap",
        ]

        # Full or partial pytest path provided (e.g., test_file.py::test_name or test_file.py)
        if test_name and ("::" in test_name or test_name.endswith(".py")):
            test_path = f"tests/bootstrap/{test_name}"
            pytest_cmd.append(test_path)
        elif test_name:
            pytest_cmd.extend(["-k", test_name, "tests/bootstrap"])
        else:
            # No filter - run all bootstrap tests
            pytest_cmd.append("tests/bootstrap")

        logger.info(f"Running: {' '.join(pytest_cmd)}")
        logger.info("")

        # Execute pytest
        result = subprocess.run(
            pytest_cmd,
            cwd=str(Path(__file__).parent.parent.parent),
        )

        exit_code = result.returncode

        # Report results
        if exit_code == 0:
            logger.info("")
            logger.info("✅ Bootstrap tests passed")
            metrics.phase = "✅ Tests passed"
        else:
            logger.info("")
            logger.info(f"❌ Bootstrap tests failed (exit code: {exit_code})")
            metrics.phase = f"❌ Tests failed (code: {exit_code})"

        # Wait for user in TUI mode
        if launch_tui:
            wait_for_user_exit()

    finally:
        monitor.stop()

    return exit_code


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--test", default=None, help="Run specific test(s) matching pattern")
    args = parser.parse_args()
    sys.exit(main(launch_tui=True, test_name=args.test))
