#!/usr/bin/env python3
"""
Integration tests command for Guardian TUI.

Acquires a test cluster, launches VMs, and runs integration tests.

Flow:
1. Acquire 1 cluster (integration tests use 5 VMs from single cluster)
2. Build VM image
3. Extract TDX measurements using first allocated IP
4. Write measurements to workspace/measurements/cluster-{N}.txt
5. Start Docker services for allocated cluster
6. Launch pytest with --cluster-ids=N
7. Pytest fixtures read measurements and configure registry
"""

import subprocess
import sys
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# Add parent directory to path
parent_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(parent_dir))

from guardian_cli.utils import load_config, require_tdx_host_ssh, require_tunnel, remote_execute
from guardian_cli.utils.vm import build_vm_image, launch_vm
from guardian_cli.utils.cluster import (
    ClusterAllocator,
    ClusterAllocation,
    clear_cluster_registry,
    start_cluster_docker_services,
)
from guardian_cli.utils.measurements import extract_measurements
from guardian_cli.tui import startup_tui, wait_for_user_exit
from guardian_cli.utils.vm_monitor import VMMonitor, VMStatus, VMState

logger = logging.getLogger("guardian.integration_tests")

HEALTH_PORT = 8443


def get_integration_tests_tab_conf(workspace: str, cluster: ClusterAllocation):
    """Generate tab configuration for a specific cluster."""
    tab_config = [
        {"name": "Guardian", "is_main": True, "default_mode": "scroll"},
        {
            "name": "Host-Docker",
            "command": "guardian",
            "args": ["ssh-host", "-i", "docker compose up --build", "-w", f"{workspace}/tests"],
            "default_mode": "normal",
        },
    ]

    # Add tabs for the first 5 VMs in the cluster
    for i, ip in enumerate(cluster.first_five_ips):
        octet = ip.split(".")[-1]
        tab_config.append(
            {
                "name": f".{octet}",
                "command": "guardian",
                "args": ["ssh", "-t", octet, "-i", "hl -F -P --tail 1000 /var/log/guardian.log"],
                "default_mode": "scroll",
            }
        )

    return tab_config


class TestMetrics:
    """Metrics tracking for integration tests with VMMonitor."""

    def __init__(self, monitor: VMMonitor):
        self.monitor = monitor

    def to_metrics_list(self):
        """Convert VM states to table format."""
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

        state_display = {
            "BOOTSTRAPPING": "[yellow]Bootstrap[/yellow]",
            "LEARNER": "[yellow]Learner  [/yellow]",
            "CANDIDATE": "[cyan]Candidate[/cyan]",
            "FOLLOWER": "[green]Follower [/green]",
            "LEADER": "[green bold]Leader   [/green bold]",
            "INVALID": "[red]Invalid  [/red]",
        }

        lines = []
        for vm in self.monitor.vms[:5]:
            icon = status_icons.get(vm.status, "[dim]?[/dim]")
            if vm.node_state is None or vm.term is None or vm.verified_peers is None:
                lines.append(f"{icon} [dim]{vm.ip:<15} {'---':<9} T-- -P[/dim]")
            else:
                node_state = state_display.get(vm.node_state, f"[white]{vm.node_state:<9}[/white]")
                term_str = f"[yellow]T{vm.term:<2}[/yellow]"
                peers_str = f"[magenta]{vm.verified_peers}P[/magenta]"
                lines.append(f"{icon} {vm.ip:<15} {node_state} {term_str} {peers_str}")

        return lines + [""] * (5 - len(lines))


def main(launch_tui=True, test_name=None):
    """Main entry point for integration tests command.

    Args:
        launch_tui: If True, launch TUI with status renderer and tab manager
        test_name: If provided, run only tests matching this pattern
    """
    logger.info("=" * 60)
    logger.info("Guardian Integration Tests")
    logger.info("=" * 60)
    logger.info("")

    config = load_config()
    workspace = config["paths"]["workspace"]

    # Pre-flight checks
    require_tdx_host_ssh(config)
    require_tunnel()

    # Acquire test cluster
    logger.info("🔒 Acquiring test cluster...")
    allocator = ClusterAllocator(config)
    cluster = allocator.acquire(purpose="integration-tests")

    test_ips = cluster.first_five_ips
    logger.info(f"✅ Acquired cluster-{cluster.cluster_id} (IPs: {test_ips[0]} - {test_ips[-1]})")

    # Create VM states for monitoring
    vm_states = [
        VMState(vm_id=f"VM-{ip.split('.')[-1]}", ip=ip, health_url=f"http://{ip}:{HEALTH_PORT}/health")
        for ip in test_ips
    ]

    monitor = VMMonitor(vm_states, check_interval=0.5, health_timeout=5)
    monitor.start()

    metrics = TestMetrics(monitor)

    if launch_tui:
        tab_conf = get_integration_tests_tab_conf(workspace, cluster)
        tab_manager, progress = startup_tui("Guardian Integration Tests", tab_conf, metrics)
    else:
        from rich.progress import Progress

        progress = Progress(disable=True)
        tab_manager = None

    exit_code = 1
    try:
        # Build VM image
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

        # Extract TDX measurements (cached globally at /tmp/guardian-rtmr-cache/{hash}/)
        logger.info("🔬 Extracting TDX measurements...")

        extraction_ip_octet = int(cluster.ips[0].split(".")[-1])

        try:
            extract_measurements(
                config=config,
                workspace=workspace,
                ip_octet=extraction_ip_octet,
                progress=progress,
            )
            logger.info("✅ Measurements extracted and cached")
        except Exception as e:
            logger.error(f"❌ Failed to extract measurements: {e}")
            logger.error("TDX hardware is required for integration tests.")
            return 1

        # Start Docker services for this cluster
        logger.info("📦 Starting Docker services...")
        if launch_tui and tab_manager:
            tab_manager.spawn_tab(2, focus=False)
        else:
            start_cluster_docker_services(config, [cluster.cluster_id], workspace)

        # Note: Registry configuration is now done by pytest fixtures
        logger.info("📝 Registry will be configured by pytest fixtures")

        # Cleanup existing test VMs for this cluster
        if not test_name:
            logger.info("🧹 Cleaning up existing test VMs...")
            for ip in test_ips:
                octet = ip.split(".")[-1]
                remote_execute(
                    config,
                    f"pkill -9 -f 'guardian-test-vm-{octet}' || true",
                    streaming=False,
                    raise_on_nonzero=False,
                )

            for vm_state in vm_states:
                try:
                    monitor.wait_for_status(vm_state, VMStatus.STOPPED, timeout=10)
                except:
                    pass
        else:
            logger.info("⏭️  Skipping VM cleanup (single-test mode)")

        def _launch_vm(vm_index: int):
            """Launch a single VM."""
            ip = test_ips[vm_index]
            octet = int(ip.split(".")[-1])
            vm_name = f"VM-{octet}"
            vm_state = vm_states[vm_index]

            launch_vm_task = progress.add_task(f"Launch {vm_name}", total=100)

            try:
                launch_vm(
                    config,
                    name=f"guardian-test-vm-{octet}",
                    mac=f"52:54:00:12:34:{octet:02x}",
                    ip=ip,
                    cid=octet,
                    bios_path=f"{workspace}/test-vm-result/OVMF_DEBUG.fd",
                    disk_path=f"{workspace}/test-vm-result/boot.img",
                )

                monitor.wait_for_status(
                    vm_state,
                    (VMStatus.LEADER, VMStatus.FOLLOWER, VMStatus.CANDIDATE),
                    timeout=120,
                )

                progress.update(launch_vm_task, completed=100)
                return vm_index, True, None

            except Exception as e:
                vm_state.status = VMStatus.INVALID
                vm_state.error_message = str(e)
                progress.update(launch_vm_task, completed=100)
                return vm_index, False, str(e)

        # Launch VMs concurrently
        logger.info(f"🚀 Launching {len(test_ips)} test VMs concurrently...")

        failed_vms = []
        with ThreadPoolExecutor(max_workers=len(test_ips)) as executor:
            futures = [executor.submit(_launch_vm, i) for i in range(len(test_ips))]

            for future in as_completed(futures):
                vm_index, success, error = future.result()
                ip = test_ips[vm_index]
                octet = ip.split(".")[-1]

                if success:
                    logger.info(f"✅ VM-{octet} online ({ip})")
                else:
                    logger.info(f"❌ VM-{octet} failed: {error}")
                    failed_vms.append((f"VM-{octet}", error))

        if failed_vms:
            logger.info("\n⚠️  Some VMs failed to launch:")
            for vm_name, error in failed_vms:
                logger.info(f"  - {vm_name}: {error}")
            logger.info("\nContinuing with available VMs...")
        else:
            logger.info(f"\n✅ All {len(test_ips)} test VMs are online and ready")

        # Auto-spawn VM log tabs in single-test mode
        if test_name and launch_tui and tab_manager:
            tab_manager.spawn_multiple_tabs([3, 4, 5, 6, 7])

        # Run pytest
        task_id = progress.add_task("Run integration tests", total=None)
        logger.info("\n🧪 Running integration tests...")

        pytest_cmd = [
            "pytest",
            f"--cluster-ids={cluster.cluster_id}",
            "-v",
            "--tb=short",
        ]

        if test_name:
            if "::" in test_name or test_name.endswith(".py"):
                test_path = f"tests/integration/{test_name}"
                pytest_cmd.append(test_path)
                logger.info(f"📍 Running specific test: {test_path}")
            else:
                pytest_cmd.extend(["tests/integration", "-k", test_name])
                logger.info(f"📍 Filtering tests with pattern: {test_name}")
        else:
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

        if launch_tui:
            wait_for_user_exit()

    finally:
        monitor.stop()
        clear_cluster_registry(config, cluster.cluster_id)
        allocator.release(cluster)

    return exit_code


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--test", default=None, help="Run specific test(s) matching pattern")
    args = parser.parse_args()
    sys.exit(main(launch_tui=True, test_name=args.test))
