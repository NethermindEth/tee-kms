"""Progressive bootstrap tests for cluster growth scenarios.

Tests cluster expansion from minimum quorum (3 nodes) to larger sizes.
The RAFT coordinator requires BOOTSTRAP_QUORUM=3 mutually-attested nodes
before it will form a cluster (see crates/consensus/src/coordinator.rs).
"""

import time

import pytest

from guardian_cli.utils.vm_monitor import VMState, VMStatus
from tests.helpers import (
    assert_cluster_size,
    assert_consistent_term,
    assert_mutual_trust,
    assert_single_leader,
    create_monitor,
    get_cluster_state,
    get_health,
    kill_vms,
    launch_vms,
    set_log_context,
)


@pytest.mark.bootstrap
def test_progressive_bootstrap(cluster_ips):
    """
    Progressive cluster growth: 3 -> 4 -> 5 nodes.

    This tests the coordinator's ability to:
    1. Bootstrap a minimum 3-node cluster
    2. Add new trusted peers to an existing cluster
    3. Maintain cluster health during expansion

    Verifies:
    - Initial 3-node cluster forms correctly
    - New nodes join as FOLLOWER (not LEADER)
    - Cluster size increments properly
    - All nodes maintain consistent term throughout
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

        # Verify initial 3-node cluster
        initial_state = get_cluster_state(test_ips[:initial_size])
        initial_leader = assert_single_leader(initial_state)
        initial_term = assert_consistent_term(initial_state)
        assert_cluster_size(initial_state, expected=3)
        print(f"Initial cluster: leader={initial_leader}, term={initial_term}")

        # Phase 2: Add node 4
        print(f"Adding node 4: {test_ips[3]}")
        launch_vms([test_ips[3]])

        monitor.vms.append(
            VMState(
                vm_id=f"VM-{test_ips[3].split('.')[-1]}",
                ip=test_ips[3],
                health_url=f"http://{test_ips[3]}:8443/health",
            )
        )
        set_log_context(test_ips[3], "test-id", "test_progressive_bootstrap", monitor)
        monitor.wait_for_status(monitor.vms[3], VMStatus.FOLLOWER, timeout=60)

        # Verify node 4 joined as follower
        health_4 = get_health(test_ips[3])
        assert health_4["status"] == "FOLLOWER", f"Node 4 should be FOLLOWER, got {health_4['status']}"

        # Phase 3: Add node 5
        print(f"Adding node 5: {test_ips[4]}")
        launch_vms([test_ips[4]])

        monitor.vms.append(
            VMState(
                vm_id=f"VM-{test_ips[4].split('.')[-1]}",
                ip=test_ips[4],
                health_url=f"http://{test_ips[4]}:8443/health",
            )
        )
        set_log_context(test_ips[4], "test-id", "test_progressive_bootstrap", monitor)
        monitor.wait_for_status(monitor.vms[4], VMStatus.FOLLOWER, timeout=60)

        # Give cluster a moment to stabilize
        time.sleep(2)

        # Verify final cluster state
        final_state = get_cluster_state(test_ips)
        final_leader = assert_single_leader(final_state)
        final_term = assert_consistent_term(final_state)
        assert_cluster_size(final_state, expected=5)
        assert_mutual_trust(test_ips, final_state)

        # Leader should remain the same (no unnecessary elections)
        assert final_leader == initial_leader, (
            f"Leader should remain stable during expansion: {initial_leader} -> {final_leader}"
        )
        print(f"Final cluster: leader={final_leader}, term={final_term}")

    finally:
        monitor.stop()


@pytest.mark.bootstrap
def test_gossip_peer_discovery(cluster_ips):
    """
    Verify gossip protocol broadcasts peer information correctly.

    This test:
    1. Launches initial 3-node cluster
    2. Launches 2 additional nodes
    3. Verifies all nodes discover each other via gossip
    4. Checks trusted_peers lists are complete on all nodes

    Verifies:
    - Gossip propagates peer advertisements
    - All nodes eventually know about all other nodes
    - trusted_peers list is complete and consistent
    """
    test_ips = cluster_ips[:5]
    kill_vms(cluster_ips)

    # Launch initial 3-node cluster
    initial_ips = test_ips[:3]
    monitor = create_monitor(initial_ips)
    launch_vms(initial_ips)

    try:
        set_log_context(initial_ips, "test-id", "test_gossip_peer_discovery", monitor)
        operational = (VMStatus.LEADER, VMStatus.FOLLOWER, VMStatus.CANDIDATE)
        for vm in monitor.vms:
            monitor.wait_for_status(vm, operational, timeout=120)

        # Verify initial cluster
        initial_state = get_cluster_state(initial_ips)
        assert_single_leader(initial_state)
        assert_cluster_size(initial_state, expected=3)
        print("Initial 3-node cluster formed")

        # Launch remaining 2 nodes simultaneously
        remaining_ips = test_ips[3:5]
        print(f"Launching remaining nodes: {remaining_ips}")
        launch_vms(remaining_ips)

        # Add to monitor
        for ip in remaining_ips:
            monitor.vms.append(
                VMState(
                    vm_id=f"VM-{ip.split('.')[-1]}",
                    ip=ip,
                    health_url=f"http://{ip}:8443/health",
                )
            )
            set_log_context(ip, "test-id", "test_gossip_peer_discovery", monitor)

        # Wait for all nodes to become operational
        for vm in monitor.vms:
            monitor.wait_for_status(vm, operational, timeout=120)

        # Give gossip time to propagate (gossip interval is typically a few seconds)
        time.sleep(5)

        # Verify all nodes have complete trusted_peers lists
        final_state = get_cluster_state(test_ips)
        assert_single_leader(final_state)
        assert_cluster_size(final_state, expected=5)

        # Verify mutual trust - this implicitly tests gossip worked
        # because nodes need to discover and attest each other
        assert_mutual_trust(test_ips, final_state)

        # Additional check: verify each node's trusted_peers contains exactly 4 peers
        # (all nodes except self)
        for ip in test_ips:
            health = final_state.health[ip]
            trusted_count = len(health["trusted_peers"])
            assert trusted_count == 4, (
                f"Node {ip} should trust 4 peers, trusts {trusted_count}: {health['trusted_peers']}"
            )

        print("All nodes discovered and trust each other via gossip")

    finally:
        monitor.stop()
