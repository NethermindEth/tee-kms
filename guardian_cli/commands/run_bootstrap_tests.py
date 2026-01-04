#!/usr/bin/env python3
"""
Bootstrap tests command for Guardian TUI.

Tests cluster initialization from scratch with fresh VM instances.
Acquires multiple test clusters to enable parallel testing.

Flow:
1. Acquire N clusters (default: 1, configurable)
2. Build VM image
3. Extract TDX measurements using first allocated IP
4. Write measurements to workspace/measurements/cluster-{N}.txt for each cluster
5. Start Docker services for allocated clusters
6. Launch pytest with --cluster-ids=0,1,2,...
7. Pytest fixtures read measurements and configure registries
"""

import subprocess
import sys
import logging
from pathlib import Path

# Add parent directory to path
parent_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(parent_dir))

from guardian_cli.utils import load_config, require_tdx_host_ssh, require_tunnel, remote_execute
from guardian_cli.utils.vm import build_vm_image
from guardian_cli.utils.measurements import extract_measurements
from guardian_cli.utils.cluster import (
    ClusterAllocator,
    ClusterAllocation,
    clear_cluster_registry,
    start_cluster_docker_services,
)
from guardian_cli.tui import startup_tui, wait_for_user_exit
from guardian_cli.utils.vm_monitor import VMMonitor, VMStatus, VMState

logger = logging.getLogger("guardian.bootstrap_tests")

HEALTH_PORT = 8443
DEFAULT_NUM_CLUSTERS = 1  # Bootstrap tests typically use 1 cluster with 10 VMs


def get_bootstrap_tests_tab_conf(workspace: str, clusters: list[ClusterAllocation]):
    """Generate tab configuration for bootstrap tests."""
    tab_config = [
        {"name": "Guardian", "is_main": True, "default_mode": "scroll"},
        {
            "name": "Host-Docker",
            "command": "guardian",
            "args": ["ssh-host", "-i", "docker compose up --build", "-w", f"{workspace}/tests"],
            "default_mode": "normal",
        },
    ]

    # Add tabs for all VMs across all clusters (limit to first cluster for TUI)
    # For multi-cluster, we only show the first cluster's VMs in tabs
    primary_cluster = clusters[0]
    for ip in primary_cluster.ips:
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
    """Metrics tracking for bootstrap tests with VMMonitor."""

    def __init__(self, monitor: VMMonitor):
        self.monitor = monitor
        self.phase = "Initializing..."

    def _format_vm_line(self, vm, status_icons, state_display) -> str:
        """Format a single VM status line."""
        icon = status_icons.get(vm.status, "[dim]?[/dim]")
        octet = vm.ip.split(".")[-1]
        if vm.node_state is None or vm.term is None or vm.verified_peers is None:
            return f"{icon} [dim].{octet:<3} {'---':<9} T-- -P[/dim]"
        else:
            node_state = state_display.get(vm.node_state, f"[white]{vm.node_state:<9}[/white]")
            term_str = f"[yellow]T{vm.term:<2}[/yellow]"
            peers_str = f"[magenta]{vm.verified_peers}P[/magenta]"
            return f"{icon} .{octet:<3} {node_state} {term_str} {peers_str}"

    def to_metrics_list(self):
        """Convert VM states to two-column format: Registry (first 5) and Gossip (last 5)."""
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

        # Split into registry (first 5) and gossip (last 5)
        registry_vms = self.monitor.vms[:5]
        gossip_vms = self.monitor.vms[5:10] if len(self.monitor.vms) > 5 else []

        lines = []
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


def main(launch_tui=True, test_name=None, num_clusters=DEFAULT_NUM_CLUSTERS):
    """Main entry point for bootstrap tests command.

    Args:
        launch_tui: If True, launch TUI with status renderer and tab manager
        test_name: If provided, run only tests matching this pattern
        num_clusters: Number of clusters to acquire (default: 1)
    """
    logger.info("=" * 60)
    logger.info("Guardian Bootstrap Tests")
    logger.info("=" * 60)
    logger.info("")

    config = load_config()
    workspace = config["paths"]["workspace"]

    # Pre-flight checks
    require_tdx_host_ssh(config)
    require_tunnel()

    # Acquire test clusters
    logger.info(f"🔒 Acquiring {num_clusters} test cluster(s)...")
    allocator = ClusterAllocator(config)
    clusters: list[ClusterAllocation] = []

    try:
        for i in range(num_clusters):
            cluster = allocator.acquire(purpose="bootstrap-tests")
            clusters.append(cluster)
            logger.info(
                f"   ✅ Acquired cluster-{cluster.cluster_id} ({cluster.ips[0]}-{cluster.ips[-1].split('.')[-1]})"
            )

        cluster_ids = [c.cluster_id for c in clusters]
        logger.info(f"✅ Acquired {len(clusters)} cluster(s): {cluster_ids}")

        # For monitoring, use the first cluster's VMs
        primary_cluster = clusters[0]
        all_ips = primary_cluster.ips

        # Create VM states for first cluster (TUI monitoring)
        vm_states = [
            VMState(vm_id=f"VM-{ip.split('.')[-1]}", ip=ip, health_url=f"http://{ip}:{HEALTH_PORT}/health")
            for ip in all_ips
        ]

        monitor = VMMonitor(vm_states, check_interval=0.5, health_timeout=5)
        monitor.start()

        metrics = TestMetrics(monitor)

        if launch_tui:
            tab_conf = get_bootstrap_tests_tab_conf(workspace, clusters)
            tab_manager, progress = startup_tui("Guardian Bootstrap Tests", tab_conf, metrics)
        else:
            from rich.progress import Progress

            progress = Progress(disable=True)
            tab_manager = None

        exit_code = 1
        try:
            # Build VM image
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

            # Extract TDX measurements using first cluster's first IP
            # Measurements are cached globally at /tmp/guardian-rtmr-cache/{hash}/
            logger.info("🔬 Extracting TDX measurements...")
            metrics.phase = "Extracting measurements..."

            extraction_ip_octet = int(clusters[0].ips[0].split(".")[-1])

            extract_measurements(
                config=config,
                workspace=workspace,
                ip_octet=extraction_ip_octet,
                progress=progress,
            )

            logger.info("✅ Measurements extracted and cached")

            # Start Docker services for allocated clusters
            logger.info("📦 Starting Docker services...")
            metrics.phase = "Starting Docker..."
            if launch_tui and tab_manager:
                tab_manager.spawn_tab(2, focus=False)
            else:
                start_cluster_docker_services(config, cluster_ids, workspace)

            # Note: Registry configuration is done by pytest fixtures
            # Fixtures use 'guardian vm read-measurements' to load from global cache
            logger.info("📝 Registry will be configured by pytest fixtures")

            # Cleanup existing test VMs (skip in single-test mode)
            if not test_name:
                logger.info("🧹 Cleaning up existing test VMs...")
                metrics.phase = "Cleaning up..."
                for cluster in clusters:
                    for ip in cluster.ips:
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

            # Run pytest with all cluster IDs
            metrics.phase = "Running tests..."
            cluster_ids_str = ",".join(str(cid) for cid in cluster_ids)
            pytest_cmd = [
                "pytest",
                f"--cluster-ids={cluster_ids_str}",
                "-v",
                "--tb=short",
                "-m",
                "bootstrap",
            ]

            if test_name and ("::" in test_name or test_name.endswith(".py")):
                test_path = f"tests/bootstrap/{test_name}"
                pytest_cmd.append(test_path)
            elif test_name:
                pytest_cmd.extend(["-k", test_name, "tests/bootstrap"])
            else:
                pytest_cmd.append("tests/bootstrap")

            logger.info(f"Running: {' '.join(pytest_cmd)}")
            logger.info("")

            result = subprocess.run(
                pytest_cmd,
                cwd=str(Path(__file__).parent.parent.parent),
            )

            exit_code = result.returncode

            if exit_code == 0:
                logger.info("")
                logger.info("✅ Bootstrap tests passed")
                metrics.phase = "✅ Tests passed"
            else:
                logger.info("")
                logger.info(f"❌ Bootstrap tests failed (exit code: {exit_code})")
                metrics.phase = f"❌ Tests failed (code: {exit_code})"

            if launch_tui:
                wait_for_user_exit()

        finally:
            monitor.stop()

    finally:
        # Release all clusters
        for cluster in clusters:
            try:
                clear_cluster_registry(config, cluster.cluster_id)
            except Exception as e:
                logger.warning(f"Failed to clear registry for cluster-{cluster.cluster_id}: {e}")
            allocator.release(cluster)

    return exit_code


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--test", default=None, help="Run specific test(s) matching pattern")
    parser.add_argument("--clusters", type=int, default=DEFAULT_NUM_CLUSTERS, help="Number of clusters to acquire")
    args = parser.parse_args()
    sys.exit(main(launch_tui=True, test_name=args.test, num_clusters=args.clusters))
