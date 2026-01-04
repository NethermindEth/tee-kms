#!/usr/bin/env python3
"""Integration tests runner: build image, launch VMs, run pytest.

This module is invoked with pre-acquired cluster IDs. Cluster acquisition
and release is handled by the CLI (test.py).
"""

import logging
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from guardian_cli.tui import startup_tui, wait_for_user_exit
from guardian_cli.utils import load_config, remote_execute
from guardian_cli.utils.cluster import cluster_id_to_ips, clear_cluster_registry
from guardian_cli.utils.measurements import extract_measurements
from guardian_cli.utils.status_renderer import ClusterVMMetrics, HEALTH_PORT
from guardian_cli.utils.vm import build_vm_image, launch_vm
from guardian_cli.utils.vm_monitor import VMMonitor, VMStatus, VMState

logger = logging.getLogger("guardian.integration_tests")

DOCKER_SERVICES_BASE = ["measurement-registry", "openobserve"]


def get_docker_cmd(workspace: str, cluster_ids: list[int]) -> str:
    """Build docker compose command for the given clusters."""
    services = DOCKER_SERVICES_BASE + [f"registry-cluster-{cid}" for cid in cluster_ids]
    return f"cd {workspace}/tests/docker && docker compose up --build {' '.join(services)}"


def get_tab_config(workspace: str, cluster_ids: list[int], test_ips: list[str]):
    """Generate tab configuration for TUI."""
    docker_cmd = get_docker_cmd(workspace, cluster_ids)

    tabs = [
        {"name": "Guardian", "is_main": True, "default_mode": "scroll"},
        {
            "name": "Host-Docker",
            "command": "guardian",
            "args": ["ssh-host", "-i", docker_cmd],
            "default_mode": "normal",
        },
    ]

    for ip in test_ips:
        octet = ip.split(".")[-1]
        tabs.append(
            {
                "name": f".{octet}",
                "command": "guardian",
                "args": ["ssh", "-t", octet, "-i", "hl -F -P --tail 1000 /var/log/guardian.log"],
                "default_mode": "scroll",
            }
        )

    return tabs


def _kill_vm(target: str) -> None:
    """Kill a VM by target octet."""
    subprocess.run(["guardian", "vm", "kill", "-t", target], capture_output=True)


def _launch_vm(config: dict, workspace: str, octet: int) -> tuple[int, bool, str | None]:
    """Launch a VM. Returns (octet, success, error)."""
    try:
        launch_vm(
            config,
            name=f"guardian-test-vm-{octet}",
            mac=f"52:54:00:12:34:{octet:02x}",
            ip=f"192.168.122.{octet}",
            cid=octet,
            bios_path=f"{workspace}/test-vm-result/OVMF_DEBUG.fd",
            disk_path=f"{workspace}/test-vm-result/boot.img",
        )
        return octet, True, None
    except Exception as e:
        return octet, False, str(e)


def main(launch_tui=True, test_name=None, cluster_ids: list[int] = None):
    """Run integration tests.

    Args:
        launch_tui: If True, launch TUI with status renderer
        test_name: If provided, run only tests matching this pattern
        cluster_ids: List of pre-acquired cluster IDs (required)
    """
    if not cluster_ids:
        logger.error("cluster_ids required")
        return 1

    logger.info("=" * 60)
    logger.info("Guardian Integration Tests")
    logger.info("=" * 60)

    config = load_config()
    workspace = config["paths"]["workspace"]

    logger.info(f"Clusters: {cluster_ids}")

    # Use first 5 IPs from primary cluster
    test_ips = cluster_id_to_ips(cluster_ids[0])[:5]
    test_octets = [int(ip.split(".")[-1]) for ip in test_ips]

    vm_states = [
        VMState(vm_id=f"VM-{ip.split('.')[-1]}", ip=ip, health_url=f"http://{ip}:{HEALTH_PORT}/health")
        for ip in test_ips
    ]

    monitor = VMMonitor(vm_states, check_interval=0.5, health_timeout=5)
    monitor.start()

    metrics = ClusterVMMetrics(monitor)

    if launch_tui:
        tab_conf = get_tab_config(workspace, cluster_ids, test_ips)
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
                "tests/docker/***",
                "pyproject.toml",
                "uv.lock",
                "Cargo.*",
                "flake.*",
            ],
            rsync_excludes=["*"],
            progress=progress,
        )

        # Extract measurements
        extraction_octet = test_octets[0]
        try:
            extract_measurements(config=config, workspace=workspace, ip_octet=extraction_octet, progress=progress)
        except Exception as e:
            logger.error(f"Failed to extract measurements: {e}")
            return 1

        # Start Docker
        logger.info("Starting Docker services...")
        docker_cmd = get_docker_cmd(workspace, cluster_ids)
        if launch_tui and tab_manager:
            tab_manager.spawn_tab(2, focus=False)
        else:
            remote_execute(config, f"{docker_cmd} -d", streaming=True)

        # Cleanup existing VMs (unless running single test)
        if not test_name:
            logger.info("Cleaning up VMs...")
            with ThreadPoolExecutor(max_workers=len(test_octets)) as executor:
                list(executor.map(lambda o: _kill_vm(str(o)), test_octets))

            for vm_state in vm_states:
                try:
                    monitor.wait_for_status(vm_state, VMStatus.STOPPED, timeout=10)
                except Exception:
                    pass

        # Launch VMs
        logger.info(f"Launching {len(test_ips)} VMs...")
        failed = []

        with ThreadPoolExecutor(max_workers=len(test_octets)) as executor:
            futures = {executor.submit(_launch_vm, config, workspace, o): o for o in test_octets}

            for future in as_completed(futures):
                octet, success, error = future.result()
                vm_idx = test_octets.index(octet)
                vm_state = vm_states[vm_idx]

                if success:
                    try:
                        monitor.wait_for_status(
                            vm_state,
                            (VMStatus.LEADER, VMStatus.FOLLOWER, VMStatus.CANDIDATE),
                            timeout=120,
                        )
                    except Exception as e:
                        vm_state.status = VMStatus.INVALID
                        vm_state.error_message = str(e)
                        failed.append((octet, str(e)))
                else:
                    vm_state.status = VMStatus.INVALID
                    vm_state.error_message = error
                    logger.warning(f"VM-{octet}: {error}")
                    failed.append((octet, error))

        if failed:
            logger.warning(f"{len(failed)} VMs failed, continuing with available")
        else:
            logger.info(f"All {len(test_ips)} VMs online")

        if test_name and launch_tui and tab_manager:
            tab_manager.spawn_multiple_tabs([3, 4, 5, 6, 7])

        # Run pytest
        pytest_cmd = ["pytest", f"--cluster-ids={','.join(map(str, cluster_ids))}", "-v", "--tb=short"]

        if test_name:
            if "::" in test_name or test_name.endswith(".py"):
                pytest_cmd.append(f"tests/integration/{test_name}")
            else:
                pytest_cmd.extend(["tests/integration", "-k", test_name])
        else:
            pytest_cmd.append("tests/integration")

        logger.info(f"Running: {' '.join(pytest_cmd)}")

        result = subprocess.run(pytest_cmd, cwd=str(Path(__file__).parent.parent.parent))
        exit_code = result.returncode

        if exit_code == 0:
            logger.info("[OK] Tests passed")
        else:
            logger.error(f"[FAIL] Tests failed (exit {exit_code})")

        if launch_tui:
            wait_for_user_exit()

    finally:
        monitor.stop()
        # Clear registries (cluster release handled by caller)
        for cid in cluster_ids:
            try:
                clear_cluster_registry(config, cid)
            except Exception:
                pass

    return exit_code


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--test", default=None, help="Test pattern")
    parser.add_argument("--cluster-ids", required=True, help="Comma-separated cluster IDs")
    args = parser.parse_args()

    cids = [int(x.strip()) for x in args.cluster_ids.split(",")]
    sys.exit(main(launch_tui=True, test_name=args.test, cluster_ids=cids))
