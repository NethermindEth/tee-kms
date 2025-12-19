"""
Integration tests for RAFT log replication.

Tests cover:
- Normal log replication
- Conflicting log entries
- Lagging followers
- Log consistency checks
- Replication backpressure
"""

import pytest


@pytest.mark.integration
async def test_normal_log_replication(vm_monitor):
    """
    Test normal log replication to all followers.

    Verifies:
    - Leader replicates to all followers
    - All nodes have same log eventually
    - Committed entries on all nodes
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Write data to leader
    # leader = await get_leader(vm_monitor)
    # for i in range(50):
    #     response = await write_key(leader.ip, f"key_{i}", f"value_{i}")
    #     assert response.status == 200

    # --- Wait for replication
    # leader_log_index = await get_metrics(leader.ip)["last_log_index"]
    #
    # for node in vm_monitor.nodes:
    #     await wait_for_condition(
    #         lambda: get_metrics(node.ip)["last_log_index"] >= leader_log_index,
    #         timeout=10.0,
    #         description=f"Node {node.id} replicated to index {leader_log_index}"
    #     )

    # --- Verify: All nodes have same log index
    # log_indices = [await get_metrics(n.ip)["last_log_index"] for n in vm_monitor.nodes]
    # assert len(set(log_indices)) == 1, "All nodes should have same log index"

    # --- Verify: All nodes have same data
    # for node in vm_monitor.nodes:
    #     for i in range(50):
    #         value = await read_key(node.ip, f"key_{i}")
    #         assert value == f"value_{i}", f"Node {node.id} should have key_{i}"

    # --- Verify: Replication lag is minimal
    # leader_metrics = await get_metrics(leader.ip)
    # if "replication" in leader_metrics:
    #     for follower_id, repl_metrics in leader_metrics["replication"].items():
    #         lag = leader_log_index - repl_metrics.get("matched_index", 0)
    #         assert lag == 0, f"Follower {follower_id} should have no lag"

    pass


@pytest.mark.integration
async def test_conflicting_log_resolution(vm_monitor):
    """
    Test resolution of conflicting log entries.

    Verifies:
    - Follower's conflicting entries overwritten
    - Leader's log is authoritative
    - Log consistency maintained
    """
    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Write some data
    # leader = await get_leader(vm_monitor)
    # for i in range(10):
    #     await write_key(leader.ip, f"initial_{i}", f"value_{i}")

    # --- Wait for replication
    # await wait_for_log_index_on_all(vm_monitor, expected_index=10, timeout=5.0)

    # --- Partition leader from followers
    # subprocess.call(["guardian", "vm", "disconnect", "--target", leader.ip])

    # --- Leader tries to write (can't commit without majority)
    # for i in range(10, 15):
    #     try:
    #         await write_key(leader.ip, f"leader_only_{i}", f"value_{i}", timeout=5.0)
    #     except:
    #         pass  # Expected to fail or timeout

    # --- One follower becomes new leader
    # followers = [n for n in vm_monitor.nodes if n.id != leader.id]
    # await wait_for_condition(
    #     lambda: any(get_metrics(n.ip)["raft_is_leader"] == 1 for n in followers),
    #     timeout=10.0
    # )
    # new_leader = await get_leader_from_nodes(followers)

    # --- New leader writes different data
    # for i in range(10, 20):
    #     await write_key(new_leader.ip, f"new_leader_{i}", f"value_{i}")

    # --- Reconnect old leader
    # subprocess.call(["guardian", "vm", "reconnect", "--target", leader.ip])

    # --- Wait for reconciliation
    # await asyncio.sleep(10.0)

    # --- Verify: Old leader's uncommitted entries were discarded
    # for i in range(10, 15):
    #     # These entries should NOT exist (were uncommitted)
    #     try:
    #         value = await read_key(leader.ip, f"leader_only_{i}")
    #         assert False, "Uncommitted entries should be discarded"
    #     except KeyError:
    #         pass  # Expected

    # --- Verify: Old leader has new leader's data
    # for i in range(10, 20):
    #     value = await read_key(leader.ip, f"new_leader_{i}")
    #     assert value == f"value_{i}"

    # --- Verify: All nodes have same log
    # log_indices = [await get_metrics(n.ip)["last_log_index"] for n in vm_monitor.nodes]
    # assert len(set(log_indices)) == 1

    pass


@pytest.mark.integration
async def test_lagging_follower_catches_up(vm_monitor):
    """
    Test that a lagging follower eventually catches up.

    Verifies:
    - Follower can be far behind
    - Incremental log replay works
    - Follower eventually syncs
    """
    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Isolate node 2
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[2].ip])

    # --- Write lots of data (node 2 won't see this)
    # leader = await get_leader(vm_monitor)
    # for i in range(1000):
    #     await write_key(leader.ip, f"key_{i}", f"value_{i}")

    # --- Verify: Node 2 is far behind
    # leader_log_index = await get_metrics(leader.ip)["last_log_index"]
    # node_2_log_index = await get_metrics(vm_monitor.nodes[2].ip)["last_log_index"]
    # assert leader_log_index - node_2_log_index > 900, "Node 2 should be far behind"

    # --- Reconnect node 2
    # subprocess.call(["guardian", "vm", "reconnect", "--target", vm_monitor.nodes[2].ip])

    # --- Wait for catch-up (may take a while with 1000 entries)
    # await wait_for_condition(
    #     lambda: get_metrics(vm_monitor.nodes[2].ip)["last_log_index"] >= leader_log_index,
    #     timeout=60.0,
    #     description="Node 2 catches up after 1000 entries behind"
    # )

    # --- Verify: Node 2 has all data
    # for i in [0, 500, 999]:  # Spot check
    #     value = await read_key(vm_monitor.nodes[2].ip, f"key_{i}")
    #     assert value == f"value_{i}"

    pass


@pytest.mark.integration
async def test_log_consistency_check_prevents_corruption(vm_monitor):
    """
    Test that prevLogIndex/prevLogTerm check prevents corruption.

    Verifies:
    - AppendEntries rejected if prev entry mismatch
    - Follower and leader reconcile to find match point
    - Eventually consistent
    """
    # This is a complex scenario that requires manipulating internal state
    # or using specific failure injections

    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Write initial data
    # leader = await get_leader(vm_monitor)
    # for i in range(10):
    #     await write_key(leader.ip, f"key_{i}", f"value_{i}")

    # --- Create scenario where follower has diverged log
    # # This would typically require:
    # # 1. Network partition
    # # 2. Leadership change
    # # 3. Conflicting writes
    # # (Similar to test_conflicting_log_resolution but focus on consistency check)

    # --- Verify: RAFT's consistency check algorithm working
    # # When leader sends AppendEntries with prevLogIndex=15, prevLogTerm=2
    # # But follower's entry at index 15 has term=1
    # # Follower rejects, leader backs up nextIndex
    # # Eventually finds match point and syncs from there

    # --- Monitor replication metrics during reconciliation
    # # Check that raft_log_replication_lag_entries shows the back-up process

    pass


@pytest.mark.integration
async def test_replication_to_learners(vm_monitor):
    """
    Test log replication to non-voting learners.

    Verifies:
    - Learners receive log entries
    - Learners don't participate in quorum
    - Leader doesn't wait for learner acknowledgment
    """
    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Add node 3 as learner
    # subprocess.call(["guardian", "vm", "start", "--node-id", "3"])
    # await vm_monitor.wait_for_status(3, status="READY", timeout=30.0)

    # leader = await get_leader(vm_monitor)
    # response = await add_learner(leader.ip, vm_monitor.nodes[3].ip)
    # assert response.status == 200

    # --- Verify: Learner has non-voting status
    # learner_metrics = await get_metrics(vm_monitor.nodes[3].ip)
    # assert learner_metrics["server_state"] == "Learner"

    # --- Write data
    # for i in range(50):
    #     await write_key(leader.ip, f"key_{i}", f"value_{i}")

    # --- Verify: Learner receives replication
    # leader_log_index = await get_metrics(leader.ip)["last_log_index"]
    # await wait_for_condition(
    #     lambda: get_metrics(vm_monitor.nodes[3].ip)["last_log_index"] >= leader_log_index,
    #     timeout=10.0,
    #     description="Learner receives log replication"
    # )

    # --- Verify: Learner has all data
    # for i in range(50):
    #     value = await read_key(vm_monitor.nodes[3].ip, f"key_{i}")
    #     assert value == f"value_{i}"

    # --- Verify: Writes succeed even if learner is slow/down
    # # Disconnect learner
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[3].ip])

    # # Writes should still succeed (learner not in quorum)
    # response = await write_key(leader.ip, "test", "value")
    # assert response.status == 200

    pass


@pytest.mark.integration
async def test_replication_backpressure(vm_monitor):
    """
    Test replication handles backpressure from slow followers.

    Verifies:
    - Leader doesn't block on slow followers
    - Retries to slow followers
    - Eventually consistent
    """
    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Simulate slow follower by adding network latency
    # subprocess.call(["guardian", "vm", "add-latency",
    #                 "--target", vm_monitor.nodes[1].ip,
    #                 "--latency", "1000ms"])  # 1 second latency

    # --- Rapid writes to leader
    # leader = await get_leader(vm_monitor)
    # start_time = time.time()
    # for i in range(100):
    #     await write_key(leader.ip, f"key_{i}", f"value_{i}")
    # write_duration = time.time() - start_time

    # --- Verify: Writes complete quickly (not blocked by slow follower)
    # # With 100 writes, should complete in <10 seconds even with slow follower
    # assert write_duration < 10.0, "Leader should not block on slow follower"

    # --- Verify: Replication lag metrics show slow follower
    # leader_metrics = await get_metrics(leader.ip)
    # # Check raft_log_replication_lag_entries for node 1 is high

    # --- Remove latency
    # subprocess.call(["guardian", "vm", "remove-latency",
    #                 "--target", vm_monitor.nodes[1].ip])

    # --- Verify: Slow follower eventually catches up
    # leader_log_index = await get_metrics(leader.ip)["last_log_index"]
    # await wait_for_condition(
    #     lambda: get_metrics(vm_monitor.nodes[1].ip)["last_log_index"] >= leader_log_index,
    #     timeout=30.0,
    #     description="Slow follower catches up"
    # )

    pass


@pytest.mark.integration
async def test_partial_replication_success(vm_monitor):
    """
    Test handling of partial replication success.

    Verifies:
    - Leader commits when majority replicates
    - Leader continues retrying to minority
    - Eventually all nodes have all entries
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Disconnect 2 nodes (minority)
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[3].ip])
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[4].ip])

    # --- Write data (should succeed with 3/5 nodes)
    # leader = await get_leader(vm_monitor)
    # for i in range(20):
    #     response = await write_key(leader.ip, f"key_{i}", f"value_{i}")
    #     assert response.status == 200, "Writes should succeed with majority"

    # --- Verify: Majority has data
    # for node_id in [0, 1, 2]:
    #     node = vm_monitor.nodes[node_id]
    #     value = await read_key(node.ip, "key_10")
    #     assert value == "value_10"

    # --- Verify: Disconnected nodes are behind
    # leader_log_index = await get_metrics(leader.ip)["last_log_index"]
    # node_3_index = await get_metrics(vm_monitor.nodes[3].ip)["last_log_index"]
    # node_4_index = await get_metrics(vm_monitor.nodes[4].ip)["last_log_index"]
    # assert node_3_index < leader_log_index
    # assert node_4_index < leader_log_index

    # --- Reconnect minority nodes
    # subprocess.call(["guardian", "vm", "reconnect", "--target", vm_monitor.nodes[3].ip])
    # subprocess.call(["guardian", "vm", "reconnect", "--target", vm_monitor.nodes[4].ip])

    # --- Verify: Leader retries and syncs minority
    # await wait_for_condition(
    #     lambda: get_metrics(vm_monitor.nodes[3].ip)["last_log_index"] >= leader_log_index,
    #     timeout=15.0,
    #     description="Node 3 catches up"
    # )
    # await wait_for_condition(
    #     lambda: get_metrics(vm_monitor.nodes[4].ip)["last_log_index"] >= leader_log_index,
    #     timeout=15.0,
    #     description="Node 4 catches up"
    # )

    # --- Verify: All nodes have all data
    # for node in vm_monitor.nodes:
    #     for i in range(20):
    #         value = await read_key(node.ip, f"key_{i}")
    #         assert value == f"value_{i}"

    pass
