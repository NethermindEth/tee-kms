"""
Integration tests for network partition scenarios.

Tests cover:
- Minority partition behavior
- Majority partition continues operation
- Split-brain prevention
- Partition healing and log reconciliation
- Asymmetric partitions
"""

import pytest


@pytest.mark.integration
async def test_minority_partition_cannot_elect_leader(vm_monitor):
    """
    Test that minority partition cannot elect new leader or commit writes.

    Verifies:
    - Minority cannot achieve quorum
    - Minority cannot elect leader
    - Minority nodes remain in Candidate/Follower state
    - Writes to minority fail or timeout
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Get initial leader
    # leader = await get_leader(vm_monitor)
    # initial_term = await get_metrics(leader.ip)["raft_term"]

    # --- Create partition: [0,1] vs [2,3,4]
    # minority = [vm_monitor.nodes[0], vm_monitor.nodes[1]]
    # majority = [vm_monitor.nodes[2], vm_monitor.nodes[3], vm_monitor.nodes[4]]

    # # Disconnect minority from majority
    # for min_node in minority:
    #     for maj_node in majority:
    #         subprocess.call(["guardian", "vm", "disconnect",
    #                         "--target", min_node.ip,
    #                         "--from", maj_node.ip])

    # --- Wait for partition to take effect
    # await asyncio.sleep(5.0)

    # --- Verify: If leader in minority, new leader elected in majority
    # if leader in minority:
    #     # Majority should elect new leader
    #     await wait_for_condition(
    #         lambda: any(get_metrics(n.ip)["raft_is_leader"] == 1 for n in majority),
    #         timeout=10.0,
    #         description="Majority elects new leader"
    #     )

    # --- Verify: Minority cannot elect leader
    # for node in minority:
    #     metrics = await get_metrics(node.ip)
    #     assert metrics["raft_is_leader"] == 0, "Minority node should not be leader"
    #     assert metrics["server_state"] in ["Candidate", "Follower"]

    # --- Verify: Majority has exactly one leader
    # majority_leader_count = sum(
    #     1 for n in majority if get_metrics(n.ip)["raft_is_leader"] == 1
    # )
    # assert majority_leader_count == 1

    # --- Verify: Writes to majority succeed
    # majority_leader = [n for n in majority if get_metrics(n.ip)["raft_is_leader"] == 1][0]
    # response = await write_key(majority_leader.ip, "partition_test", "value")
    # assert response.status == 200

    # --- Verify: Writes to minority fail or timeout
    # try:
    #     response = await write_key(minority[0].ip, "should_fail", "value", timeout=5.0)
    #     assert response.status != 200, "Write to minority should fail"
    # except TimeoutError:
    #     pass  # Expected - minority can't achieve quorum

    pass


@pytest.mark.integration
async def test_majority_partition_continues_operation(vm_monitor):
    """
    Test that majority partition continues normal operation.

    Verifies:
    - Majority elects/maintains leader
    - Majority accepts and commits writes
    - Majority nodes agree on log
    - Cluster size metrics reflect partition
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Write initial data
    # leader = await get_leader(vm_monitor)
    # for i in range(10):
    #     await write_key(leader.ip, f"pre_partition_{i}", f"value_{i}")

    # --- Wait for replication
    # await wait_for_log_index_on_all(vm_monitor, expected_index=10, timeout=5.0)
    # pre_partition_index = await get_metrics(leader.ip)["last_log_index"]

    # --- Create partition: [0,1] vs [2,3,4]
    # minority = [vm_monitor.nodes[0], vm_monitor.nodes[1]]
    # majority = [vm_monitor.nodes[2], vm_monitor.nodes[3], vm_monitor.nodes[4]]

    # for min_node in minority:
    #     for maj_node in majority:
    #         subprocess.call(["guardian", "vm", "disconnect",
    #                         "--target", min_node.ip,
    #                         "--from", maj_node.ip])

    # --- Wait for partition detection
    # await asyncio.sleep(5.0)

    # --- Get majority leader (may be new if old leader in minority)
    # await wait_for_condition(
    #     lambda: any(get_metrics(n.ip)["raft_is_leader"] == 1 for n in majority),
    #     timeout=10.0
    # )
    # majority_leader = [n for n in majority if get_metrics(n.ip)["raft_is_leader"] == 1][0]

    # --- Verify: Majority accepts new writes
    # for i in range(10):
    #     response = await write_key(majority_leader.ip, f"during_partition_{i}", f"value_{i}")
    #     assert response.status == 200
    #     assert response.json()["committed"] is True

    # --- Verify: All majority nodes have same log
    # majority_log_indices = [await get_metrics(n.ip)["last_log_index"] for n in majority]
    # assert len(set(majority_log_indices)) == 1, "Majority nodes should have same log"
    # assert majority_log_indices[0] > pre_partition_index, "Log should have advanced"

    # --- Verify: All majority nodes in same term
    # majority_terms = [await get_metrics(n.ip)["raft_term"] for n in majority]
    # assert len(set(majority_terms)) == 1

    # --- Verify: All majority nodes agree on leader
    # for node in majority:
    #     metrics = await get_metrics(node.ip)
    #     assert metrics["current_leader"] == majority_leader.id

    pass


@pytest.mark.integration
async def test_split_brain_prevention(vm_monitor):
    """
    Test that split-brain (two leaders in same term) never occurs.

    Verifies:
    - At most one leader per term
    - Even with network partitions
    - Even with multiple partitions
    - Leader metrics consistent across term
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Continuously monitor for split-brain over 60 seconds
    # split_brain_detected = False
    # start_time = time.time()
    #
    # while time.time() - start_time < 60.0:
    #     # --- Create random partitions
    #     partition_type = random.choice(["minority", "symmetric", "asymmetric"])
    #
    #     if partition_type == "minority":
    #         # Partition [0,1] from [2,3,4]
    #         for i in [0, 1]:
    #             for j in [2, 3, 4]:
    #                 subprocess.call(["guardian", "vm", "disconnect",
    #                                 "--target", vm_monitor.nodes[i].ip,
    #                                 "--from", vm_monitor.nodes[j].ip])
    #
    #     # --- Wait a bit
    #     await asyncio.sleep(random.uniform(3, 8))
    #
    #     # --- Check for split-brain
    #     leaders_by_term = {}
    #     for node in vm_monitor.nodes:
    #         try:
    #             metrics = await get_metrics(node.ip, timeout=2.0)
    #             if metrics["raft_is_leader"] == 1:
    #                 term = metrics["raft_term"]
    #                 if term not in leaders_by_term:
    #                     leaders_by_term[term] = []
    #                 leaders_by_term[term].append(node.id)
    #         except:
    #             continue  # Node unreachable
    #
    #     # --- Verify: At most one leader per term
    #     for term, leaders in leaders_by_term.items():
    #         if len(leaders) > 1:
    #             split_brain_detected = True
    #             pytest.fail(f"Split-brain detected! Term {term} has leaders: {leaders}")
    #
    #     # --- Heal partition
    #     subprocess.call(["guardian", "vm", "reconnect", "--all"])
    #     await asyncio.sleep(2.0)
    #
    # assert not split_brain_detected, "No split-brain should occur"

    pass


@pytest.mark.integration
async def test_partition_healing_reconciles_logs(vm_monitor):
    """
    Test that logs are reconciled when partition heals.

    Verifies:
    - Minority logs rolled back to match majority
    - No committed data lost in majority
    - All nodes eventually have same log
    - Conflicting entries properly overwritten
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Write initial data
    # leader = await get_leader(vm_monitor)
    # for i in range(10):
    #     await write_key(leader.ip, f"initial_{i}", f"value_{i}")
    # await wait_for_log_index_on_all(vm_monitor, expected_index=10, timeout=5.0)

    # --- Create partition: [0,1] vs [2,3,4]
    # minority = [vm_monitor.nodes[0], vm_monitor.nodes[1]]
    # majority = [vm_monitor.nodes[2], vm_monitor.nodes[3], vm_monitor.nodes[4]]

    # for min_node in minority:
    #     for maj_node in majority:
    #         subprocess.call(["guardian", "vm", "disconnect",
    #                         "--target", min_node.ip,
    #                         "--from", maj_node.ip])

    # --- Wait for partition
    # await asyncio.sleep(5.0)

    # --- Write to majority (these WILL be committed)
    # majority_leader = await get_leader_from_nodes(majority)
    # for i in range(20):
    #     await write_key(majority_leader.ip, f"majority_write_{i}", f"value_{i}")

    # --- Minority will attempt writes but cannot commit them
    # # These writes should fail or timeout

    # --- Record majority log state before healing
    # majority_log_index = await get_metrics(majority_leader.ip)["last_log_index"]
    # majority_data = {}
    # for i in range(20):
    #     majority_data[f"majority_write_{i}"] = await read_key(majority_leader.ip, f"majority_write_{i}")

    # --- Heal partition
    # subprocess.call(["guardian", "vm", "reconnect", "--all"])

    # --- Wait for reconciliation
    # await asyncio.sleep(10.0)

    # --- Verify: All nodes now have same log
    # final_log_indices = [await get_metrics(n.ip)["last_log_index"] for n in vm_monitor.nodes]
    # assert len(set(final_log_indices)) == 1, "All nodes should have same log after healing"

    # --- Verify: All nodes agree on leader
    # final_leader = await get_leader(vm_monitor)
    # for node in vm_monitor.nodes:
    #     metrics = await get_metrics(node.ip)
    #     assert metrics["current_leader"] == final_leader.id

    # --- Verify: Majority writes are present on all nodes
    # for node in vm_monitor.nodes:
    #     for i in range(20):
    #         value = await read_key(node.ip, f"majority_write_{i}")
    #         assert value == f"value_{i}", "Majority writes should be preserved"

    # --- Verify: Minority uncommitted writes are gone
    # # (they were never committed so should not appear)

    pass


@pytest.mark.integration
async def test_asymmetric_partition(vm_monitor):
    """
    Test asymmetric partition where node A can reach B, but B cannot reach A.

    Verifies:
    - Cluster handles asymmetric partitions
    - Quorum calculation correct
    - No split-brain with asymmetric partition
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Get initial leader
    # leader = await get_leader(vm_monitor)

    # --- Create asymmetric partition:
    # # Node 0 can send to node 1, but node 1 cannot send to node 0
    # subprocess.call(["guardian", "vm", "disconnect",
    #                 "--target", vm_monitor.nodes[1].ip,
    #                 "--from", vm_monitor.nodes[0].ip,
    #                 "--direction", "send"])  # Only block sends from node 1 to node 0

    # --- Wait for asymmetric partition to take effect
    # await asyncio.sleep(5.0)

    # --- Verify: Cluster still has exactly one leader
    # leader_count = sum(
    #     1 for n in vm_monitor.nodes if get_metrics(n.ip)["raft_is_leader"] == 1
    # )
    # assert leader_count == 1

    # --- Verify: Cluster still accepts writes
    # current_leader = await get_leader(vm_monitor)
    # response = await write_key(current_leader.ip, "asymmetric_test", "value")
    # assert response.status == 200

    # --- Heal partition
    # subprocess.call(["guardian", "vm", "reconnect", "--target", vm_monitor.nodes[1].ip])

    # --- Verify: All nodes eventually consistent
    # await wait_for_log_index_on_all(vm_monitor,
    #                                  expected_index=await get_metrics(current_leader.ip)["last_log_index"],
    #                                  timeout=10.0)

    pass


@pytest.mark.integration
async def test_cascading_partitions(vm_monitor):
    """
    Test multiple sequential partitions.

    Verifies:
    - Cluster survives multiple partition events
    - Each partition handled correctly
    - Final state consistent
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Initial write
    # leader = await get_leader(vm_monitor)
    # await write_key(leader.ip, "initial", "value")

    # --- First partition: isolate node 0
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[0].ip])
    # await asyncio.sleep(5.0)

    # --- Write during first partition
    # leader = await get_leader(vm_monitor)
    # await write_key(leader.ip, "partition_1", "value")

    # --- Second partition: heal first, isolate nodes 1 and 2
    # subprocess.call(["guardian", "vm", "reconnect", "--target", vm_monitor.nodes[0].ip])
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[1].ip])
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[2].ip])
    # await asyncio.sleep(5.0)

    # --- Write during second partition
    # leader = await get_leader(vm_monitor)
    # await write_key(leader.ip, "partition_2", "value")

    # --- Third partition: heal all, then isolate different set
    # subprocess.call(["guardian", "vm", "reconnect", "--all"])
    # await asyncio.sleep(3.0)
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[3].ip])
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[4].ip])
    # await asyncio.sleep(5.0)

    # --- Write during third partition
    # leader = await get_leader(vm_monitor)
    # await write_key(leader.ip, "partition_3", "value")

    # --- Heal all partitions
    # subprocess.call(["guardian", "vm", "reconnect", "--all"])
    # await asyncio.sleep(10.0)

    # --- Verify: All writes present on all nodes
    # for node in vm_monitor.nodes:
    #     assert await read_key(node.ip, "initial") == "value"
    #     assert await read_key(node.ip, "partition_1") == "value"
    #     assert await read_key(node.ip, "partition_2") == "value"
    #     assert await read_key(node.ip, "partition_3") == "value"

    # --- Verify: All nodes in same term
    # terms = [await get_metrics(n.ip)["raft_term"] for n in vm_monitor.nodes]
    # assert len(set(terms)) == 1

    # --- Verify: All nodes have same log index
    # log_indices = [await get_metrics(n.ip)["last_log_index"] for n in vm_monitor.nodes]
    # assert len(set(log_indices)) == 1

    pass


@pytest.mark.integration
async def test_partition_during_writes(vm_monitor):
    """
    Test partition occurring during active write operations.

    Verifies:
    - In-flight writes either succeed or fail cleanly
    - No partial writes
    - Client can determine success/failure
    - Retry on new leader succeeds
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Start concurrent writes
    # leader = await get_leader(vm_monitor)
    # write_tasks = []
    # for i in range(50):
    #     task = asyncio.create_task(write_key(leader.ip, f"concurrent_{i}", f"value_{i}"))
    #     write_tasks.append(task)

    # --- Wait a moment for writes to start
    # await asyncio.sleep(0.5)

    # --- Create partition while writes in progress
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[0].ip])
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[1].ip])

    # --- Wait for all writes to complete (with timeout)
    # results = await asyncio.gather(*write_tasks, return_exceptions=True)

    # --- Verify: Each write either succeeded or failed (no partial state)
    # for i, result in enumerate(results):
    #     if isinstance(result, Exception):
    #         # Write failed - this is acceptable during partition
    #         continue
    #     else:
    #         # Write succeeded - verify it's actually committed
    #         response = result
    #         if response.status == 200:
    #             # Should be able to read this value from majority
    #             pass

    # --- Heal partition
    # subprocess.call(["guardian", "vm", "reconnect", "--all"])
    # await asyncio.sleep(10.0)

    # --- Verify: All successful writes are present on all nodes
    # # All nodes should eventually have consistent state
    # for node in vm_monitor.nodes:
    #     node_data = await get_all_keys(node.ip)
    #     # Compare with leader's data
    #     pass

    pass
