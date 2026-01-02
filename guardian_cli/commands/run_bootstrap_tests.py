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

# Bootstrap tests use IPs 20-29
# Registry nodes: .20-.24 (in measurement registry, discoverable via registry)
# Gossip nodes: .25-.29 (NOT in registry, must discover via gossip)
REGISTRY_VM_IPS = [f"192.168.122.{20 + i}" for i in range(5)]  # .20-.24
GOSSIP_VM_IPS = [f"192.168.122.{25 + i}" for i in range(5)]  # .25-.29
ALL_VM_IPS = REGISTRY_VM_IPS + GOSSIP_VM_IPS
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

    # Registry VM tabs (.20-.26)
    for octet in range(20, 27):
        tab_config.append(
            {
                "name": f".{octet}",
                "command": "guardian",
                "args": ["ssh", "-t", str(octet), "-i", "hl -F -P --tail 1000 /var/log/guardian.log"],
                "default_mode": "scroll",
            }
        )

    return tab_config


class TestMetrics:
    """Metrics tracking for bootstrap tests with VMMonitor."""

    def __init__(self, monitor: VMMonitor):
        self.monitor = monitor
        self.phase = "Initializing..."

    def _format_vm_line(self, vm, status_icons, state_display) -> str:
        """Format a single VM status line."""
        icon = status_icons.get(vm.status, "[dim]?[/dim]")
        # If any health data is missing, gray out the entire line
        if vm.node_state is None or vm.term is None or vm.verified_peers is None:
            return f"{icon} [dim].{vm.ip.split('.')[-1]:<3} {'---':<9} T-- -P[/dim]"
        else:
            node_state = state_display.get(vm.node_state, f"[white]{vm.node_state:<9}[/white]")
            term_str = f"[yellow]T{vm.term:<2}[/yellow]"
            peers_str = f"[magenta]{vm.verified_peers}P[/magenta]"
            return f"{icon} .{vm.ip.split('.')[-1]:<3} {node_state} {term_str} {peers_str}"

    def to_metrics_list(self):
        """Convert VM states to table format with two columns: Registry (.20-.24) and Gossip (.25-.29)."""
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

        # Map uppercase API state to formatted display string with color (9 char width)
        state_display = {
            "BOOTSTRAPPING": "[yellow]Bootstrap[/yellow]",
            "LEARNER": "[yellow]Learner  [/yellow]",
            "CANDIDATE": "[cyan]Candidate[/cyan]",
            "FOLLOWER": "[green]Follower [/green]",
            "LEADER": "[green bold]Leader   [/green bold]",
            "INVALID": "[red]Invalid  [/red]",
        }

        # Split VMs into registry (.20-.24) and gossip (.25-.29) groups
        registry_vms = [vm for vm in self.monitor.vms if int(vm.ip.split(".")[-1]) < 25]
        gossip_vms = [vm for vm in self.monitor.vms if int(vm.ip.split(".")[-1]) >= 25]

        lines = []

        # Display side by side (5 rows) with vertical separator
        for i in range(5):
            left = ""
            right = ""

            if i < len(registry_vms):
                left = self._format_vm_line(registry_vms[i], status_icons, state_display)
            else:
                left = " " * 28

            if i < len(gossip_vms):
                right = self._format_vm_line(gossip_vms[i], status_icons, state_display)
            else:
                right = ""

            lines.append(f"{left} [dim]│[/dim] {right}")

        return lines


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

    # Create VM states for both registry nodes (.20-.24) and gossip nodes (.25-.29)
    vm_states = []
    for i, ip in enumerate(REGISTRY_VM_IPS):
        vm_states.append(
            VMState(vm_id=f"VM-{ip.split('.')[-1]}", ip=ip, health_url=f"http://{ip}:{HEALTH_PORT}/health")
        )
    for i, ip in enumerate(GOSSIP_VM_IPS):
        vm_states.append(
            VMState(vm_id=f"VM-{ip.split('.')[-1]}", ip=ip, health_url=f"http://{ip}:{HEALTH_PORT}/health")
        )

    # Initialize VM monitor
    monitor = VMMonitor(vm_states, check_interval=0.5, health_timeout=5)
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
