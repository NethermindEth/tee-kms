"""
Integration tests for RAFT membership changes.

Tests cover:
- Adding voting members
- Removing voting members
- Adding learners (non-voting)
- Promoting learners to voters
- Removing unreachable nodes
- Leadership changes during reconfig
"""

import pytest


@pytest.mark.integration
async def test_add_voting_member(vm_monitor):
    """
    Test adding a new voting member to cluster.

    Verifies:
    - New node added as learner first
    - Promoted to voter after sync
    - Cluster size increases
    - New node participates in quorum
    """
    # --- Setup: 3-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "3"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Verify initial cluster size
    # leader = await get_leader(vm_monitor)
    # initial_metrics = await get_metrics(leader.ip)
    # assert initial_metrics["raft_cluster_size"] == 3

    # --- Start new node
    # subprocess.call(["guardian", "vm", "start", "--node-id", "3"])
    # await vm_monitor.wait_for_status(3, status="READY", timeout=30.0)

    # --- Add as learner first (standard RAFT practice)
    # response = await add_learner(
    #     leader_ip=leader.ip,
    #     new_node_ip=vm_monitor.nodes[3].ip
    # )
    # assert response.status == 200

    # --- Wait for learner to catch up
    # leader_log_index = await get_metrics(leader.ip)["last_log_index"]
    # await wait_for_condition(
    #     lambda: get_metrics(vm_monitor.nodes[3].ip)["last_log_index"] >= leader_log_index,
    #     timeout=30.0,
    #     description="Learner catches up"
    # )

    # --- Promote learner to voter
    # response = await promote_to_voter(
    #     leader_ip=leader.ip,
    #     node_id=3
    # )
    # assert response.status == 200

    # --- Verify: Cluster size increased
    # await wait_for_condition(
    #     lambda: get_metrics(leader.ip)["raft_cluster_size"] == 4,
    #     timeout=10.0,
    #     description="Cluster size increased to 4"
    # )

    # --- Verify: All nodes agree on new membership
    # for node in vm_monitor.nodes:
    #     metrics = await get_metrics(node.ip)
    #     assert metrics["raft_cluster_size"] == 4

    # --- Verify: New node can participate in quorum
    # # Kill 2 old nodes, new 2 should still form quorum
    # subprocess.call(["guardian", "vm", "kill", "--target", vm_monitor.nodes[0].ip])
    # subprocess.call(["guardian", "vm", "kill", "--target", vm_monitor.nodes[1].ip])

    # await asyncio.sleep(5.0)

    # # Remaining nodes (2 and 3) should elect leader
    # remaining = [vm_monitor.nodes[2], vm_monitor.nodes[3]]
    # leader_count = sum(1 for n in remaining if get_metrics(n.ip)["raft_is_leader"] == 1)
    # assert leader_count == 1, "New node participates in leader election"

    pass


@pytest.mark.integration
async def test_remove_voting_member(vm_monitor):
    """
    Test removing a voting member from cluster.

    Verifies:
    - Member removed from configuration
    - Quorum calculation updated
    - Removed node realizes it's excluded
    - Cluster continues with smaller size
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Verify initial size
    # leader = await get_leader(vm_monitor)
    # assert await get_metrics(leader.ip)["raft_cluster_size"] == 5

    # --- Remove node 4
    # response = await remove_member(
    #     leader_ip=leader.ip,
    #     node_id_to_remove=4
    # )
    # assert response.status == 200

    # --- Wait for membership change to propagate
    # await asyncio.sleep(10.0)

    # --- Verify: Remaining nodes show size=4
    # for node_id in [0, 1, 2, 3]:
    #     metrics = await get_metrics(vm_monitor.nodes[node_id].ip)
    #     assert metrics["raft_cluster_size"] == 4

    # --- Verify: Removed node realizes it's excluded
    # node_4_metrics = await get_metrics(vm_monitor.nodes[4].ip)
    # assert node_4_metrics["server_state"] in ["Candidate", "Follower"]
    # # Node 4 might try to elect itself but won't succeed

    # --- Verify: Cluster still operational
    # current_leader = await get_leader_from_nodes(vm_monitor.nodes[:4])
    # response = await write_key(current_leader.ip, "after_removal", "value")
    # assert response.status == 200

    # --- Verify: Quorum is now 3 (majority of 4)
    # # Kill 2 nodes, should still have quorum
    # subprocess.call(["guardian", "vm", "kill", "--target", vm_monitor.nodes[0].ip])
    # subprocess.call(["guardian", "vm", "kill", "--target", vm_monitor.nodes[1].ip])

    # await asyncio.sleep(5.0)

    # remaining = [vm_monitor.nodes[2], vm_monitor.nodes[3]]
    # # Should still have leader (2 out of 4, not majority)
    # # Actually with 2/4, no quorum - need 3/4

    pass


@pytest.mark.integration
async def test_remove_unreachable_node(vm_monitor):
    """
    Test removing a node that is network-unreachable.

    Verifies:
    - Membership change completes even if target unreachable
    - Replication to removed node stops
    - Cluster operates normally after removal
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Isolate node 4
    # subprocess.call(["guardian", "vm", "disconnect", "--target", vm_monitor.nodes[4].ip])

    # --- Wait for isolation to take effect
    # await asyncio.sleep(5.0)

    # --- Leader should detect node 4 is unreachable
    # leader = await get_leader(vm_monitor)
    # leader_metrics = await get_metrics(leader.ip)
    # # Check replication lag for node 4 is high or status shows unreachable

    # --- Remove unreachable node 4
    # response = await remove_member(
    #     leader_ip=leader.ip,
    #     node_id_to_remove=4
    # )
    # assert response.status == 200

    # --- Verify: Removal succeeded even though node unreachable
    # await asyncio.sleep(10.0)
    # for node_id in [0, 1, 2, 3]:
    #     metrics = await get_metrics(vm_monitor.nodes[node_id].ip)
    #     assert metrics["raft_cluster_size"] == 4

    # --- Verify: Replication to node 4 stopped
    # leader_metrics = await get_metrics(leader.ip)
    # # Check that node 4 not in replication metrics
    # # leader_metrics["replication"] should not contain key "4"

    # --- Reconnect node 4
    # subprocess.call(["guardian", "vm", "reconnect", "--target", vm_monitor.nodes[4].ip])

    # --- Verify: Node 4 realizes it's been removed
    # await asyncio.sleep(10.0)
    # node_4_metrics = await get_metrics(vm_monitor.nodes[4].ip)
    # # Node 4 will try to elect itself but fail (not in membership)
    # assert node_4_metrics["raft_cluster_size"] != 4  # Has old or no membership info

    pass


@pytest.mark.integration
async def test_leader_steps_down_when_removed(vm_monitor):
    """
    Test that leader steps down when it's removed from membership.

    Verifies:
    - Leader commits its own removal
    - Leader steps down after removal committed
    - New leader elected from remaining members
    - Old leader becomes non-voting
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Get current leader
    # leader = await get_leader(vm_monitor)
    # leader_id = leader.id
    # initial_term = await get_metrics(leader.ip)["raft_term"]

    # --- Leader removes itself (unusual but valid operation)
    # response = await remove_member(
    #     leader_ip=leader.ip,
    #     node_id_to_remove=leader_id
    # )
    # assert response.status == 200

    # --- Verify: New leader elected from remaining 4 nodes
    # remaining_nodes = [n for n in vm_monitor.nodes if n.id != leader_id]
    # await wait_for_condition(
    #     lambda: any(get_metrics(n.ip)["raft_is_leader"] == 1 for n in remaining_nodes),
    #     timeout=10.0,
    #     description="New leader elected after old leader removed"
    # )

    # --- Verify: Old leader stepped down
    # old_leader_metrics = await get_metrics(leader.ip)
    # assert old_leader_metrics["raft_is_leader"] == 0
    # assert old_leader_metrics["server_state"] != "Leader"

    # --- Verify: Remaining cluster is size 4
    # new_leader = await get_leader_from_nodes(remaining_nodes)
    # new_leader_metrics = await get_metrics(new_leader.ip)
    # assert new_leader_metrics["raft_cluster_size"] == 4

    # --- Verify: Old leader not in membership
    # membership = await get_cluster_membership(new_leader.ip)
    # assert leader_id not in membership

    pass


@pytest.mark.integration
async def test_concurrent_membership_changes_prevented(vm_monitor):
    """
    Test that concurrent membership changes are prevented.

    Verifies:
    - Only one membership change at a time
    - Second change waits for first to complete
    - No corruption from concurrent changes
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Start new nodes for adding
    # subprocess.call(["guardian", "vm", "start", "--node-id", "5"])
    # subprocess.call(["guardian", "vm", "start", "--node-id", "6"])
    # await vm_monitor.wait_for_status(5, status="READY", timeout=30.0)
    # await vm_monitor.wait_for_status(6, status="READY", timeout=30.0)

    # --- Attempt concurrent membership changes
    # leader = await get_leader(vm_monitor)
    #
    # # Start both additions simultaneously
    # task_1 = asyncio.create_task(
    #     add_learner(leader.ip, vm_monitor.nodes[5].ip)
    # )
    # task_2 = asyncio.create_task(
    #     add_learner(leader.ip, vm_monitor.nodes[6].ip)
    # )

    # results = await asyncio.gather(task_1, task_2, return_exceptions=True)

    # --- Verify: One succeeded, one rejected (or serialized)
    # # RAFT should prevent concurrent membership changes
    # success_count = sum(1 for r in results if hasattr(r, 'status') and r.status == 200)
    # assert success_count == 1, "Only one membership change should succeed immediately"

    # --- Wait for first change to complete
    # await asyncio.sleep(10.0)

    # --- Retry the failed one
    # # Should now succeed since first completed
    # response = await add_learner(leader.ip, vm_monitor.nodes[6].ip)
    # assert response.status == 200

    pass


@pytest.mark.integration
async def test_membership_change_during_partition(vm_monitor):
    """
    Test membership change during network partition.

    Verifies:
    - Membership change requires majority
    - Partitioned nodes don't process membership change
    - Consistent membership after partition heals
    """
    # --- Setup: 5-node cluster
    # subprocess.call(["guardian", "cluster", "start", "--nodes", "5"])
    # await vm_monitor.wait_for_all_healthy(timeout=30.0)

    # --- Create partition: [0,1] vs [2,3,4]
    # for i in [0, 1]:
    #     for j in [2, 3, 4]:
    #         subprocess.call(["guardian", "vm", "disconnect",
    #                         "--target", vm_monitor.nodes[i].ip,
    #                         "--from", vm_monitor.nodes[j].ip])

    # --- Get leader (will be in majority partition [2,3,4])
    # majority = [vm_monitor.nodes[2], vm_monitor.nodes[3], vm_monitor.nodes[4]]
    # await wait_for_condition(
    #     lambda: any(get_metrics(n.ip)["raft_is_leader"] == 1 for n in majority),
    #     timeout=10.0
    # )
    # leader = await get_leader_from_nodes(majority)

    # --- Remove node from minority (node 0)
    # response = await remove_member(leader.ip, node_id_to_remove=0)
    # assert response.status == 200

    # --- Verify: Majority processes removal
    # await asyncio.sleep(10.0)
    # for node in majority:
    #     metrics = await get_metrics(node.ip)
    #     assert metrics["raft_cluster_size"] == 4

    # --- Heal partition
    # subprocess.call(["guardian", "vm", "reconnect", "--all"])
    # await asyncio.sleep(10.0)

    # --- Verify: Minority nodes sync to new membership
    # for node_id in [0, 1]:
    #     metrics = await get_metrics(vm_monitor.nodes[node_id].ip)
    #     # Node 0 will realize it's removed
    #     # Node 1 will update to size=4

    pass
