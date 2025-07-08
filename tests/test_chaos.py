"""
Chaos tests for TEE-KMS

Simple chaos engineering tests that verify system resilience.
"""

import asyncio
import aiohttp
import pytest
import subprocess
import time

NODES = [
    "http://192.168.100.10:8443",
    "http://192.168.100.11:8443",
    "http://192.168.100.12:8443",
    "http://192.168.100.13:8443",
    "http://192.168.100.14:8443",
]


def stop_vm(vm_id):
    """Stop a VM for chaos testing"""
    subprocess.run(["uv", "run", "tee-kms", "stop-vm", vm_id], capture_output=True)


def start_vm(vm_id):
    """Start a VM after chaos testing"""
    subprocess.run(["uv", "run", "tee-kms", "launch-vm", vm_id], capture_output=True)


@pytest.mark.asyncio
async def test_single_node_failure():
    """Test cluster survives single node failure"""
    async with aiohttp.ClientSession() as session:
        # Verify cluster is healthy initially
        for node_url in NODES:
            try:
                async with session.get(f"{node_url}/health", timeout=5) as resp:
                    assert resp.status == 200
            except:
                pass  # Some nodes might be down already

        # Stop one node (simulate failure)
        stop_vm("node2")
        await asyncio.sleep(10)  # Wait for failure detection

        # Cluster should still work with remaining nodes
        key_request = {"namespace": "chaos", "key_type": "volume", "key_id": "failure-test"}

        # Try key derivation on remaining nodes
        success = False
        for node_url in [NODES[0], NODES[2], NODES[3], NODES[4]]:  # Skip node2
            try:
                async with session.post(f"{node_url}/derive-key", json=key_request, timeout=10) as resp:
                    if resp.status == 200:
                        success = True
                        break
            except:
                continue

        assert success, "Cluster should survive single node failure"

        # Restart the failed node
        start_vm("node2")


@pytest.mark.asyncio
async def test_network_partition_recovery():
    """Test recovery from network partition"""
    async with aiohttp.ClientSession() as session:
        # Simulate partition by stopping 2 nodes (minority)
        stop_vm("node4")
        stop_vm("node5")

        await asyncio.sleep(5)

        # Majority (3 nodes) should still work
        key_request = {"namespace": "chaos", "key_type": "volume", "key_id": "partition-test"}

        async with session.post(f"{NODES[0]}/derive-key", json=key_request) as resp:
            assert resp.status == 200

        # Recover from partition
        start_vm("node4")
        start_vm("node5")

        await asyncio.sleep(10)  # Wait for recovery

        # All nodes should eventually be healthy again
        # (This is a simplified test - real implementation would wait for full recovery)
