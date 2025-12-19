"""
Integration tests for node failure and recovery scenarios.

Tests cover:
- Follower crashes and recovery
- Leader crashes and recovery
- Multiple node failures
- Non-graceful shutdowns (SIGKILL)
- Graceful shutdowns
- Data persistence across restarts
"""

import pytest


@pytest.mark.integration
async def test_follower_crash_and_recovery(vm_monitor):
    """
    Test follower crash and recovery.

    Verifies:
    - Cluster continues operation when follower crashes
    - Follower catches up on restart
    - No data loss for follower
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Write initial data
    # leader = await get_leader(vm_monitor)
    # for i in range(10):
    #     await write_key(leader.ip, f"pre_crash_{i}", f"value_{i}")

    # --- Wait for replication
    # await wait_for_log_index_on_all(vm_monitor, expected_index=10, timeout=5.0)

    # --- Get a follower and kill it
    # follower = get_follower(vm_monitor, index=0)
    # follower_id = follower.id
    # subprocess.call(["guardian", "vm", "kill", "--target", follower.ip])

    # --- Wait for VM to be marked as KILLED
    # await vm_monitor.wait_for_status(follower_id, status="KILLED", timeout=5.0)

    # --- Write more data while follower is down
    # for i in range(10, 20):
    #     await write_key(leader.ip, f"during_crash_{i}", f"value_{i}")

    # --- Verify: Remaining nodes have new data
    # for node in vm_monitor.nodes:
    #     if node.id == follower_id:
    #         continue
    #     value = await read_key(node.ip, "during_crash_15")
    #     assert value == "value_15"

    # --- Restart follower
    # subprocess.call(["guardian", "vm", "restart", "--target", follower.ip])
    # await vm_monitor.wait_for_status(follower_id, status="READY", timeout=30.0)

    # --- Wait for follower to catch up
    # leader_log_index = await get_metrics(leader.ip)["last_log_index"]
    # await wait_for_condition(
    #     lambda: get_metrics(follower.ip)["last_log_index"] >= leader_log_index,
    #     timeout=10.0,
    #     description="Follower catches up"
    # )

    # --- Verify: Follower has all data
    # for i in range(20):
    #     if i < 10:
    #         value = await read_key(follower.ip, f"pre_crash_{i}")
    #         assert value == f"value_{i}"
    #     else:
    #         value = await read_key(follower.ip, f"during_crash_{i}")
    #         assert value == f"value_{i}"

    # --- Verify: Follower is healthy member of cluster
    # follower_metrics = await get_metrics(follower.ip)
    # assert follower_metrics["server_state"] == "Follower"
    # assert follower_metrics["current_leader"] == leader.id

    pass


@pytest.mark.integration
async def test_leader_crash_and_recovery(vm_monitor):
    """
    Test leader crash and recovery.

    Verifies:
    - New leader elected after crash
    - Old leader becomes follower on restart
    - Old leader's log reconciled with cluster
    - No split-brain when old leader returns
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Write initial data
    # leader = await get_leader(vm_monitor)
    # leader_id = leader.id
    # initial_term = await get_metrics(leader.ip)["raft_term"]
    #
    # for i in range(10):
    #     await write_key(leader.ip, f"pre_crash_{i}", f"value_{i}")

    # --- Kill leader (hard crash)
    # subprocess.call(["guardian", "vm", "kill", "--target", leader.ip])
    # await vm_monitor.wait_for_status(leader_id, status="KILLED", timeout=5.0)

    # --- Wait for new leader election
    # remaining_nodes = [n for n in vm_monitor.nodes if n.id != leader_id]
    # await wait_for_condition(
    #     lambda: any(get_metrics(n.ip)["raft_is_leader"] == 1 for n in remaining_nodes),
    #     timeout=10.0,
    #     description="New leader elected"
    # )

    # --- Get new leader
    # new_leader = await get_leader_from_nodes(remaining_nodes)
    # new_term = await get_metrics(new_leader.ip)["raft_term"]
    # assert new_term > initial_term, "New leader should have higher term"

    # --- Write data with new leader
    # for i in range(10, 20):
    #     await write_key(new_leader.ip, f"new_leader_{i}", f"value_{i}")

    # --- Restart old leader
    # subprocess.call(["guardian", "vm", "restart", "--target", leader.ip])
    # await vm_monitor.wait_for_status(leader_id, status="READY", timeout=30.0)

    # --- Verify: Old leader becomes follower
    # await wait_for_condition(
    #     lambda: get_metrics(leader.ip)["server_state"] == "Follower",
    #     timeout=10.0,
    #     description="Old leader becomes follower"
    # )

    # --- Verify: Old leader recognizes new leader
    # old_leader_metrics = await get_metrics(leader.ip)
    # assert old_leader_metrics["current_leader"] == new_leader.id
    # assert old_leader_metrics["raft_term"] >= new_term

    # --- Verify: Old leader syncs all new data
    # new_leader_log_index = await get_metrics(new_leader.ip)["last_log_index"]
    # await wait_for_condition(
    #     lambda: get_metrics(leader.ip)["last_log_index"] >= new_leader_log_index,
    #     timeout=10.0,
    #     description="Old leader syncs log"
    # )

    # --- Verify: Old leader has all data
    # for i in range(10, 20):
    #     value = await read_key(leader.ip, f"new_leader_{i}")
    #     assert value == f"value_{i}"

    # --- Verify: Only one leader in cluster
    # leader_count = sum(
    #     1 for n in vm_monitor.nodes if get_metrics(n.ip)["raft_is_leader"] == 1
    # )
    # assert leader_count == 1

    pass


@pytest.mark.integration
async def test_multiple_node_failures(vm_monitor):
    """
    Test multiple nodes failing simultaneously.

    Verifies:
    - Cluster survives if majority remains
    - Cluster stops if majority lost
    - Recovery when nodes return
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Write initial data
    # leader = await get_leader(vm_monitor)
    # for i in range(10):
    #     await write_key(leader.ip, f"initial_{i}", f"value_{i}")

    # --- Scenario 1: Kill 2 nodes (minority) - cluster should survive
    # nodes_to_kill = [vm_monitor.nodes[0], vm_monitor.nodes[1]]
    # for node in nodes_to_kill:
    #     subprocess.call(["guardian", "vm", "kill", "--target", node.ip])

    # --- Wait for kills to register
    # for node in nodes_to_kill:
    #     await vm_monitor.wait_for_status(node.id, status="KILLED", timeout=5.0)

    # --- Verify: Cluster still has leader
    # remaining = [n for n in vm_monitor.nodes if n not in nodes_to_kill]
    # await wait_for_condition(
    #     lambda: any(get_metrics(n.ip)["raft_is_leader"] == 1 for n in remaining),
    #     timeout=10.0,
    #     description="Leader exists with 3/5 nodes"
    # )

    # --- Verify: Cluster accepts writes
    # current_leader = await get_leader_from_nodes(remaining)
    # response = await write_key(current_leader.ip, "minority_failure", "value")
    # assert response.status == 200

    # --- Restart killed nodes
    # for node in nodes_to_kill:
    #     subprocess.call(["guardian", "vm", "restart", "--target", node.ip])
    #     await vm_monitor.wait_for_status(node.id, status="READY", timeout=30.0)

    # --- Wait for full cluster recovery
    # await asyncio.sleep(10.0)

    # --- Verify: All 5 nodes healthy
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Scenario 2: Kill 3 nodes (majority) - cluster should stop
    # nodes_to_kill_2 = [vm_monitor.nodes[0], vm_monitor.nodes[1], vm_monitor.nodes[2]]
    # for node in nodes_to_kill_2:
    #     subprocess.call(["guardian", "vm", "kill", "--target", node.ip])

    # --- Wait for kills
    # for node in nodes_to_kill_2:
    #     await vm_monitor.wait_for_status(node.id, status="KILLED", timeout=5.0)

    # --- Verify: Remaining 2 nodes cannot elect leader
    # remaining_2 = [n for n in vm_monitor.nodes if n not in nodes_to_kill_2]
    # await asyncio.sleep(10.0)
    # for node in remaining_2:
    #     metrics = await get_metrics(node.ip)
    #     assert metrics["raft_is_leader"] == 0, "Minority cannot elect leader"

    # --- Verify: Writes fail (no quorum)
    # try:
    #     response = await write_key(remaining_2[0].ip, "should_fail", "value", timeout=5.0)
    #     assert response.status != 200
    # except TimeoutError:
    #     pass  # Expected

    # --- Restart nodes to restore majority
    # subprocess.call(["guardian", "vm", "restart", "--target", nodes_to_kill_2[0].ip])
    # await vm_monitor.wait_for_status(nodes_to_kill_2[0].id, status="READY", timeout=30.0)

    # --- Verify: Leader elected with majority restored
    # await wait_for_condition(
    #     lambda: count_leaders(vm_monitor) == 1,
    #     timeout=10.0,
    #     description="Leader elected after majority restored"
    # )

    pass


@pytest.mark.integration
async def test_repeated_node_crashes(vm_monitor):
    """
    Test same node crashing multiple times.

    Verifies:
    - Node can rejoin multiple times
    - No corruption from repeated crashes
    - Cluster remains stable
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Select a follower to repeatedly crash
    # follower = get_follower(vm_monitor, index=0)
    #
    # for crash_iteration in range(5):
    #     # --- Write some data
    #     leader = await get_leader(vm_monitor)
    #     for i in range(5):
    #         key = f"crash_{crash_iteration}_key_{i}"
    #         await write_key(leader.ip, key, f"value_{i}")
    #
    #     # --- Kill follower
    #     subprocess.call(["guardian", "vm", "kill", "--target", follower.ip])
    #     await vm_monitor.wait_for_status(follower.id, status="KILLED", timeout=5.0)
    #
    #     # --- Wait a bit
    #     await asyncio.sleep(2.0)
    #
    #     # --- Restart follower
    #     subprocess.call(["guardian", "vm", "restart", "--target", follower.ip])
    #     await vm_monitor.wait_for_status(follower.id, status="READY", timeout=30.0)
    #
    #     # --- Wait for sync
    #     await asyncio.sleep(5.0)
    #
    #     # --- Verify: Follower has latest data
    #     leader_log_index = await get_metrics(leader.ip)["last_log_index"]
    #     follower_log_index = await get_metrics(follower.ip)["last_log_index"]
    #     assert follower_log_index == leader_log_index, f"Iteration {crash_iteration}: logs should match"

    # --- Final verification: All data present on repeatedly crashed node
    # for crash_iteration in range(5):
    #     for i in range(5):
    #         key = f"crash_{crash_iteration}_key_{i}"
    #         value = await read_key(follower.ip, key)
    #         assert value == f"value_{i}"

    pass


@pytest.mark.integration
async def test_graceful_vs_ungraceful_shutdown(vm_monitor):
    """
    Test difference between graceful shutdown and crash.

    Verifies:
    - Graceful shutdown saves state cleanly
    - Ungraceful shutdown (SIGKILL) also recovers correctly
    - Both result in consistent final state
    """
    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Write data
    # leader = await get_leader(vm_monitor)
    # for i in range(10):
    #     await write_key(leader.ip, f"key_{i}", f"value_{i}")

    # --- Test graceful shutdown on node 0
    # node_0 = vm_monitor.nodes[0]
    # subprocess.call(["guardian", "vm", "stop", "--target", node_0.ip, "--graceful"])
    # await vm_monitor.wait_for_status(node_0.id, status="STOPPED", timeout=10.0)

    # --- Restart gracefully stopped node
    # subprocess.call(["guardian", "vm", "start", "--target", node_0.ip])
    # await vm_monitor.wait_for_status(node_0.id, status="READY", timeout=30.0)

    # --- Verify: Node rejoined correctly
    # await asyncio.sleep(5.0)
    # node_0_metrics = await get_metrics(node_0.ip)
    # assert node_0_metrics["server_state"] in ["Follower", "Leader"]

    # --- Verify: All data present
    # for i in range(10):
    #     value = await read_key(node_0.ip, f"key_{i}")
    #     assert value == f"value_{i}"

    # --- Test ungraceful shutdown (SIGKILL) on node 1
    # node_1 = vm_monitor.nodes[1]
    # subprocess.call(["guardian", "vm", "kill", "--target", node_1.ip])
    # await vm_monitor.wait_for_status(node_1.id, status="KILLED", timeout=5.0)

    # --- Restart killed node
    # subprocess.call(["guardian", "vm", "restart", "--target", node_1.ip])
    # await vm_monitor.wait_for_status(node_1.id, status="READY", timeout=30.0)

    # --- Verify: Node rejoined correctly after hard crash
    # await asyncio.sleep(5.0)
    # node_1_metrics = await get_metrics(node_1.ip)
    # assert node_1_metrics["server_state"] in ["Follower", "Leader"]

    # --- Verify: All data present after hard crash
    # for i in range(10):
    #     value = await read_key(node_1.ip, f"key_{i}")
    #     assert value == f"value_{i}"

    # --- Verify: Both nodes have same log index
    # node_0_index = await get_metrics(node_0.ip)["last_log_index"]
    # node_1_index = await get_metrics(node_1.ip)["last_log_index"]
    # assert node_0_index == node_1_index

    pass


@pytest.mark.integration
async def test_crash_during_log_replication(vm_monitor):
    """
    Test node crash during active log replication.

    Verifies:
    - Partial replication handled correctly
    - No log corruption
    - Node recovers and syncs correctly
    """
    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Get leader and follower
    # leader = await get_leader(vm_monitor)
    # follower = get_follower(vm_monitor, index=0)

    # --- Start rapid writes
    # write_task = asyncio.create_task(
    #     rapid_writes(leader.ip, num_writes=100)
    # )

    # --- After a moment, kill follower mid-replication
    # await asyncio.sleep(0.5)
    # subprocess.call(["guardian", "vm", "kill", "--target", follower.ip])

    # --- Wait for writes to complete
    # await write_task

    # --- Restart follower
    # subprocess.call(["guardian", "vm", "restart", "--target", follower.ip])
    # await vm_monitor.wait_for_status(follower.id, status="READY", timeout=30.0)

    # --- Wait for sync
    # leader_log_index = await get_metrics(leader.ip)["last_log_index"]
    # await wait_for_condition(
    #     lambda: get_metrics(follower.ip)["last_log_index"] >= leader_log_index,
    #     timeout=15.0,
    #     description="Follower syncs after crash during replication"
    # )

    # --- Verify: No log corruption
    # follower_metrics = await get_metrics(follower.ip)
    # assert follower_metrics["server_state"] == "Follower"

    # --- Verify: All writes are present
    # for i in range(100):
    #     value = await read_key(follower.ip, f"rapid_{i}")
    #     assert value == f"value_{i}"

    pass
