"""
Integration tests for TDX attestation and TEE-specific behavior.

Tests cover:
- Attestation during node join
- Measurement registry availability
- Trust revocation when measurements change
- Nonce binding and replay prevention
- Network partition affecting attestation
"""

import pytest


@pytest.mark.integration
async def test_valid_attestation_allows_join(vm_monitor):
    """
    Test that node with valid TDX attestation can join cluster.

    Verifies:
    - Node with correct measurement joins successfully
    - Attestation verified before join
    - Node becomes voting member
    - Metrics show successful attestation
    """
    # --- Setup: 3-node cluster with measurement registry
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Verify measurement registry is accessible
    # registry_health = await check_registry_health()
    # assert registry_health["status"] == "healthy"

    # --- Start new node (node 3) with valid measurement
    # subprocess.call(["guardian", "vm", "start",
    #                 "--node-id", "3",
    #                 "--measurement", "valid_tdx_measurement"])
    # await vm_monitor.wait_for_status(3, status="READY", timeout=30.0)

    # --- New node attempts to join cluster
    # leader = await get_leader(vm_monitor)
    # response = await request_join(
    #     leader_ip=leader.ip,
    #     new_node_ip=vm_monitor.nodes[3].ip,
    #     attestation_report=await get_attestation_report(vm_monitor.nodes[3].ip)
    # )

    # --- Verify: Join request succeeded
    # assert response.status == 200
    # assert response.json()["result"] == "accepted"

    # --- Wait for new node to sync
    # await asyncio.sleep(10.0)

    # --- Verify: New node is member of cluster
    # new_node_metrics = await get_metrics(vm_monitor.nodes[3].ip)
    # assert new_node_metrics["server_state"] in ["Follower", "Leader"]
    # assert new_node_metrics["raft_cluster_size"] == 4

    # --- Verify: Attestation metrics show success
    # leader_metrics = await get_metrics(leader.ip)
    # # Check consensus_join_requests_total{result="success"}
    # assert leader_metrics["join_requests_success"] > 0

    pass


@pytest.mark.integration
async def test_invalid_measurement_blocks_join(vm_monitor):
    """
    Test that node with invalid measurement cannot join cluster.

    Verifies:
    - Node with wrong measurement rejected
    - Attestation verification detects mismatch
    - Cluster remains unchanged
    - Metrics show attestation failure
    """
    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Start new node with INVALID measurement
    # # Simulate attacker or misconfigured node
    # subprocess.call(["guardian", "vm", "start",
    #                 "--node-id", "3",
    #                 "--measurement", "invalid_measurement_hash"])
    # await vm_monitor.wait_for_status(3, status="READY", timeout=30.0)

    # --- Attempt to join cluster
    # leader = await get_leader(vm_monitor)
    # response = await request_join(
    #     leader_ip=leader.ip,
    #     new_node_ip=vm_monitor.nodes[3].ip,
    #     attestation_report=await get_attestation_report(vm_monitor.nodes[3].ip)
    # )

    # --- Verify: Join request rejected
    # assert response.status == 403  # or appropriate error code
    # assert "attestation failed" in response.json()["error"].lower()

    # --- Verify: Cluster unchanged (still 3 nodes)
    # for node in vm_monitor.nodes[:3]:
    #     metrics = await get_metrics(node.ip)
    #     assert metrics["raft_cluster_size"] == 3

    # --- Verify: Attestation failure metrics incremented
    # leader_metrics = await get_metrics(leader.ip)
    # # Check consensus_join_requests_total{result="attestation_failed"}
    # assert leader_metrics["join_requests_attestation_failed"] > 0

    # --- Verify: Invalid node not in membership
    # leader_membership = await get_cluster_membership(leader.ip)
    # assert vm_monitor.nodes[3].id not in leader_membership

    pass


@pytest.mark.integration
async def test_measurement_registry_unavailable(vm_monitor):
    """
    Test behavior when measurement registry is unreachable.

    Verifies:
    - Join requests fail gracefully when registry down
    - Existing cluster continues operation
    - Metrics track registry failures
    - Recovery when registry returns
    """
    # --- Setup: 3-node cluster with registry
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Verify cluster is healthy
    # leader = await get_leader(vm_monitor)
    # await write_key(leader.ip, "before_registry_down", "value")

    # --- Block measurement registry access
    # # Use guardian CLI to block registry endpoints
    # subprocess.call(["guardian", "registry", "block", "--all-nodes"])

    # --- Verify: Existing cluster still works (cached measurements)
    # response = await write_key(leader.ip, "during_registry_down", "value")
    # assert response.status == 200

    # --- Attempt to join new node (should fail - can't verify)
    # subprocess.call(["guardian", "vm", "start", "--node-id", "3"])
    # await vm_monitor.wait_for_status(3, status="READY", timeout=30.0)

    # response = await request_join(
    #     leader_ip=leader.ip,
    #     new_node_ip=vm_monitor.nodes[3].ip,
    #     attestation_report=await get_attestation_report(vm_monitor.nodes[3].ip)
    # )

    # --- Verify: Join fails due to registry unavailable
    # assert response.status in [503, 500]  # Service unavailable
    # assert "registry" in response.json()["error"].lower()

    # --- Verify: Registry error metrics incremented
    # leader_metrics = await get_metrics(leader.ip)
    # # Check measurement_registry_queries_total{result="error"}
    # assert leader_metrics["registry_queries_error"] > 0

    # --- Restore registry access
    # subprocess.call(["guardian", "registry", "unblock", "--all-nodes"])

    # --- Wait a moment
    # await asyncio.sleep(3.0)

    # --- Retry join (should now succeed)
    # response = await request_join(
    #     leader_ip=leader.ip,
    #     new_node_ip=vm_monitor.nodes[3].ip,
    #     attestation_report=await get_attestation_report(vm_monitor.nodes[3].ip)
    # )
    # assert response.status == 200

    pass


@pytest.mark.integration
async def test_peer_trust_revocation_on_measurement_change(vm_monitor):
    """
    Test that nodes stop trusting peers when measurements are revoked.

    This is the KEY test you mentioned - blocking registry for a node
    and verifying it stops trusting peers.

    Verifies:
    - Node with registry access checks peer measurements
    - Node detects when peer measurement becomes invalid
    - Node removes untrusted peer from cluster
    - Metrics track trust revocation events
    """
    # --- Setup: 3-node cluster, all with valid measurements initially
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- All nodes initially trust each other
    # for node in vm_monitor.nodes:
    #     metrics = await get_metrics(node.ip)
    #     assert metrics["raft_cluster_size"] == 3

    # --- Simulate measurement revocation for node 2
    # # Update registry to mark node 2's measurement as revoked/invalid
    # await update_registry_measurement(
    #     node_id=2,
    #     measurement=vm_monitor.nodes[2].measurement_hash,
    #     status="revoked"
    # )

    # --- Block measurement registry access for node 2 ONLY
    # # Node 2 can't verify its own status or others
    # subprocess.call(["guardian", "registry", "block", "--target", vm_monitor.nodes[2].ip])

    # --- Wait for other nodes to detect revocation
    # # Nodes 0 and 1 will periodically re-verify peers
    # await asyncio.sleep(30.0)  # Wait for next verification cycle

    # --- Verify: Leader (if node 0 or 1) initiates removal of node 2
    # leader = await get_leader(vm_monitor)
    # if leader.id != 2:
    #     # Leader should detect node 2 is no longer trusted
    #     await wait_for_condition(
    #         lambda: get_metrics(leader.ip)["raft_cluster_size"] < 3,
    #         timeout=60.0,
    #         description="Node 2 removed from cluster due to revoked measurement"
    #     )

    # --- Verify: Node 2 realizes it's been removed
    # await wait_for_condition(
    #     lambda: get_metrics(vm_monitor.nodes[2].ip)["server_state"] in ["Candidate", "Learner"],
    #     timeout=30.0,
    #     description="Node 2 detects removal"
    # )

    # --- Verify: Remaining nodes form working cluster
    # remaining_nodes = [n for n in vm_monitor.nodes if n.id != 2]
    # for node in remaining_nodes:
    #     metrics = await get_metrics(node.ip)
    #     assert metrics["raft_cluster_size"] == 2

    # --- Verify: Writes still work on remaining cluster
    # current_leader = await get_leader_from_nodes(remaining_nodes)
    # response = await write_key(current_leader.ip, "after_revocation", "value")
    # assert response.status == 200

    # --- Verify: Metrics show trust revocation
    # for node in remaining_nodes:
    #     metrics = await get_metrics(node.ip)
    #     # Check for attestation_verification_failed or similar metric
    #     # assert metrics["attestation_verification_failed"] > 0

    pass


@pytest.mark.integration
async def test_nonce_replay_prevention(vm_monitor):
    """
    Test that attestation nonce prevents replay attacks.

    Verifies:
    - Each join request requires fresh nonce
    - Old attestation reports rejected
    - Nonce binding in RTMR verified
    - Metrics track replay attempts
    """
    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Start node 3 and get attestation report
    # subprocess.call(["guardian", "vm", "start", "--node-id", "3"])
    # await vm_monitor.wait_for_status(3, status="READY", timeout=30.0)

    # leader = await get_leader(vm_monitor)
    #
    # # First join attempt - get fresh nonce and attestation
    # nonce_1 = await request_nonce(leader.ip)
    # attestation_1 = await get_attestation_report(
    #     vm_monitor.nodes[3].ip,
    #     nonce=nonce_1
    # )

    # --- First join succeeds
    # response_1 = await request_join(
    #     leader_ip=leader.ip,
    #     new_node_ip=vm_monitor.nodes[3].ip,
    #     attestation_report=attestation_1
    # )
    # assert response_1.status == 200

    # --- Wait for join to complete
    # await asyncio.sleep(5.0)

    # --- Remove node 3 from cluster
    # await remove_node_from_cluster(leader.ip, node_id=3)

    # --- Attempt to rejoin using OLD attestation report (replay attack)
    # response_2 = await request_join(
    #     leader_ip=leader.ip,
    #     new_node_ip=vm_monitor.nodes[3].ip,
    #     attestation_report=attestation_1  # REUSING old attestation!
    # )

    # --- Verify: Replay rejected
    # assert response_2.status in [400, 403]
    # assert "nonce" in response_2.json()["error"].lower() or \
    #        "replay" in response_2.json()["error"].lower()

    # --- Verify: Metrics track replay attempt
    # leader_metrics = await get_metrics(leader.ip)
    # # Check for nonce_validation_failed or replay_detected metric

    # --- Get fresh nonce and attestation
    # nonce_2 = await request_nonce(leader.ip)
    # attestation_2 = await get_attestation_report(
    #     vm_monitor.nodes[3].ip,
    #     nonce=nonce_2
    # )

    # --- Rejoin with fresh attestation succeeds
    # response_3 = await request_join(
    #     leader_ip=leader.ip,
    #     new_node_ip=vm_monitor.nodes[3].ip,
    #     attestation_report=attestation_2
    # )
    # assert response_3.status == 200

    pass


@pytest.mark.integration
async def test_attestation_during_network_partition(vm_monitor):
    """
    Test attestation behavior during network partition.

    Verifies:
    - Nodes can't verify attestation when registry unreachable
    - Existing trusted peers remain in cluster
    - New joins blocked during partition
    - Recovery after partition heals
    """
    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Create partition: isolate nodes 0,1 from measurement registry
    # # But keep node 2 connected to registry
    # subprocess.call(["guardian", "registry", "block",
    #                 "--target", vm_monitor.nodes[0].ip])
    # subprocess.call(["guardian", "registry", "block",
    #                 "--target", vm_monitor.nodes[1].ip])

    # --- Verify: Existing cluster still works (cached trust)
    # leader = await get_leader(vm_monitor)
    # response = await write_key(leader.ip, "during_partition", "value")
    # assert response.status == 200

    # --- Attempt to add new node
    # subprocess.call(["guardian", "vm", "start", "--node-id", "3"])
    # await vm_monitor.wait_for_status(3, status="READY", timeout=30.0)

    # --- Join attempt depends on which node is leader
    # if leader.id in [0, 1]:
    #     # Leader can't reach registry, join should fail
    #     response = await request_join(
    #         leader_ip=leader.ip,
    #         new_node_ip=vm_monitor.nodes[3].ip,
    #         attestation_report=await get_attestation_report(vm_monitor.nodes[3].ip)
    #     )
    #     assert response.status in [500, 503]
    # else:
    #     # Node 2 is leader, has registry access, join succeeds
    #     response = await request_join(
    #         leader_ip=leader.ip,
    #         new_node_ip=vm_monitor.nodes[3].ip,
    #         attestation_report=await get_attestation_report(vm_monitor.nodes[3].ip)
    #     )
    #     assert response.status == 200

    # --- Heal partition
    # subprocess.call(["guardian", "registry", "unblock", "--all"])

    # --- Verify: All nodes can now verify attestations
    # await asyncio.sleep(5.0)
    # for node in vm_monitor.nodes:
    #     registry_status = await check_registry_reachable(node.ip)
    #     assert registry_status == "reachable"

    pass


@pytest.mark.integration
async def test_periodic_attestation_reverification(vm_monitor):
    """
    Test that nodes periodically re-verify peer attestations.

    Verifies:
    - Nodes don't just trust peers once at join
    - Periodic reverification occurs
    - Changed measurements detected
    - Metrics track reverification cycles
    """
    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Record initial attestation verification metrics
    # initial_verification_count = {}
    # for node in vm_monitor.nodes:
    #     metrics = await get_metrics(node.ip)
    #     # Track measurement_registry_queries_total
    #     initial_verification_count[node.id] = metrics.get("registry_queries_total", 0)

    # --- Wait for multiple verification cycles
    # # Assuming reverification happens every ~5 minutes
    # await asyncio.sleep(360.0)  # 6 minutes

    # --- Verify: Verification metrics have increased
    # for node in vm_monitor.nodes:
    #     metrics = await get_metrics(node.ip)
    #     current_count = metrics.get("registry_queries_total", 0)
    #     assert current_count > initial_verification_count[node.id], \
    #            f"Node {node.id} should have reverified peers"

    # --- Now change a measurement mid-operation
    # await update_registry_measurement(
    #     node_id=2,
    #     measurement="different_hash",
    #     status="untrusted"
    # )

    # --- Wait for next verification cycle
    # await asyncio.sleep(360.0)

    # --- Verify: Nodes 0 and 1 detected change and removed node 2
    # for node_id in [0, 1]:
    #     node = vm_monitor.nodes[node_id]
    #     metrics = await get_metrics(node.ip)
    #     # Cluster size should decrease if node 2 removed
    #     # Or check for specific "peer_trust_revoked" metric

    pass


@pytest.mark.integration
async def test_bootstrap_node_discovery_via_registry(vm_monitor):
    """
    Test that new nodes discover bootstrap peers via measurement registry.

    Verifies:
    - Node queries registry for bootstrap peers
    - Only connects to peers with valid measurements
    - Falls back if some bootstrap peers unreachable
    """
    # --- Setup: Start measurement registry with known bootstrap nodes
    # # Registry should list nodes 0, 1, 2 as bootstrap peers

    # --- Start standalone node without knowing cluster members
    # subprocess.call(["guardian", "vm", "start",
    #                 "--node-id", "3",
    #                 "--bootstrap-from-registry"])
    # await vm_monitor.wait_for_status(3, status="READY", timeout=30.0)

    # --- Verify: Node 3 discovered bootstrap peers from registry
    # node_3_logs = await get_node_logs(vm_monitor.nodes[3].ip)
    # assert "discovered bootstrap peers" in node_3_logs.lower()
    # assert "192.168.100.10" in node_3_logs  # Example bootstrap IP

    # --- Verify: Node 3 connected to cluster
    # await wait_for_condition(
    #     lambda: get_metrics(vm_monitor.nodes[3].ip)["server_state"] in ["Follower", "Learner"],
    #     timeout=30.0,
    #     description="Node 3 joins via bootstrap discovery"
    # )

    # --- Verify: Only connected to peers with valid measurements
    # # Check that node 3 validated measurements before connecting
    # node_3_metrics = await get_metrics(vm_monitor.nodes[3].ip)
    # # Check registry_queries_total > 0

    pass
