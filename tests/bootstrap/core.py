"""Bootstrap tests for cluster initialization and RAFT setup."""

import pytest
import requests

from tests.utils import launch_vms, create_monitor, wait_for_ready, kill_vms, set_log_context
from guardian_cli.utils.vm_monitor import VMStatus


@pytest.mark.bootstrap
def test_cluster_bootstrap(cluster_ips):
    """5-node cluster forms from scratch."""
    test_ips = cluster_ips[:5]
    targets = [int(ip.split(".")[-1]) for ip in test_ips]

    kill_vms(cluster_ips)
    launch_vms(targets)

    monitor = create_monitor(test_ips)
    try:
        set_log_context(test_ips, "test-id", "test_cluster_bootstrap", monitor)
        wait_for_ready(monitor)
    finally:
        monitor.stop()


@pytest.mark.bootstrap
def test_registry_bootstrap(cluster_ips):
    """3-node cluster with measurement registry security."""
    test_ips = cluster_ips[:3]
    targets = [int(ip.split(".")[-1]) for ip in test_ips]

    kill_vms(cluster_ips)
    launch_vms(targets)

    monitor = create_monitor(test_ips)
    try:
        set_log_context(test_ips, "test-id", "test_registry_bootstrap", monitor)
        wait_for_ready(monitor)
    finally:
        monitor.stop()


@pytest.mark.bootstrap
def test_progressive_bootstrap(cluster_ips):
    """Progressive cluster growth: 2 -> 3 -> 4 -> 5 nodes."""
    test_ips = cluster_ips[:5]
    all_targets = [int(ip.split(".")[-1]) for ip in test_ips]

    kill_vms(cluster_ips)
    launch_vms(all_targets[:2])

    monitor = create_monitor(test_ips[:2])
    try:
        set_log_context(test_ips[:2], "test-id", "test_progressive_bootstrap", monitor)
        wait_for_ready(monitor)
        monitor.stop()

        for size in [3, 4, 5]:
            launch_vms([all_targets[size - 1]])
            monitor = create_monitor(test_ips[:size])
            set_log_context(test_ips[:size], "test-id", "test_progressive_bootstrap", monitor)
            wait_for_ready(monitor)
            monitor.stop()

        # Verify final state
        for ip in test_ips:
            health = requests.get(f"http://{ip}:8443/health", timeout=5).json()
            assert health["status"] in ["LEADER", "FOLLOWER", "CANDIDATE"]
            assert health["cluster_size"] == 5
    finally:
        if monitor:
            monitor.stop()
