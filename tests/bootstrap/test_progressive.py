"""Progressive bootstrap tests for cluster growth scenarios.

Tests cluster expansion from minimum quorum (3 nodes) to larger sizes.
The RAFT coordinator requires BOOTSTRAP_QUORUM=3 mutually-attested nodes
before it will form a cluster (see crates/consensus/src/coordinator.rs).
"""

import pytest
import requests

from tests.utils import launch_vms, create_monitor, kill_vms, set_log_context
from guardian_cli.utils.vm_monitor import VMState, VMStatus


@pytest.mark.bootstrap
def test_progressive_bootstrap(cluster_ips):
    """Progressive cluster growth: 3 -> 4 -> 5 nodes.

    This tests the coordinator's ability to:
    1. Bootstrap a minimum 3-node cluster
    2. Add new trusted peers to an existing cluster
    3. Maintain cluster health during expansion

    """
    test_ips = cluster_ips[:5]
    kill_vms(cluster_ips)

    initial_size = 3
    monitor = create_monitor(test_ips[:initial_size])
    launch_vms(test_ips[:initial_size])

    try:
        set_log_context(test_ips[:initial_size], "test-id", "test_progressive_bootstrap", monitor)
        operational = (VMStatus.LEADER, VMStatus.FOLLOWER, VMStatus.CANDIDATE)
        for vm in monitor.vms:
            monitor.wait_for_status(vm, operational, timeout=120)

        # Verify initial cluster formed
        for ip in test_ips[:initial_size]:
            health = requests.get(f"http://{ip}:8443/health", timeout=5).json()
            assert health["status"] in ["LEADER", "FOLLOWER", "CANDIDATE"], (
                f"Node {ip} not operational: {health['status']}"
            )
            assert health["cluster_size"] == initial_size, f"Node {ip} has wrong cluster_size: {health['cluster_size']}"

        # Phase 2: Add node 4
        launch_vms([test_ips[3]])

        monitor.vms.append(
            VMState(
                vm_id=f"VM-{test_ips[3].split('.')[-1]}", ip=test_ips[3], health_url=f"http://{test_ips[3]}:8443/health"
            )
        )

        set_log_context(test_ips[3], "test-id", "test_progressive_bootstrap", monitor)

        monitor.wait_for_status(monitor.vms[3], VMStatus.FOLLOWER, timeout=60)

        # Phase 3: Add node 5
        launch_vms([test_ips[4]])

        monitor.vms.append(
            VMState(
                vm_id=f"VM-{test_ips[4].split('.')[-1]}", ip=test_ips[4], health_url=f"http://{test_ips[4]}:8443/health"
            )
        )
        set_log_context(test_ips[4], "test-id", "test_progressive_bootstrap", monitor)
        monitor.wait_for_status(monitor.vms[4], VMStatus.FOLLOWER, timeout=60)

        # Verify final state - all 5 nodes operational
        for ip in test_ips:
            health = requests.get(f"http://{ip}:8443/health", timeout=5).json()
            assert health["status"] in ["LEADER", "FOLLOWER", "CANDIDATE"], (
                f"Node {ip} not operational in final cluster"
            )
            assert health["cluster_size"] == 5, f"Node {ip} cluster_size should be 5, got {health['cluster_size']}"

    finally:
        monitor.stop()
