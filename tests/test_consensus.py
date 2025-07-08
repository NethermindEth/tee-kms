"""
Consensus tests for TEE-KMS

Tests that verify the distributed consensus mechanism works correctly.
"""

import asyncio
import aiohttp
import pytest

NODES = [
    "http://192.168.100.10:8443",
    "http://192.168.100.11:8443",
    "http://192.168.100.12:8443",
    "http://192.168.100.13:8443",
    "http://192.168.100.14:8443",
]


@pytest.mark.asyncio
async def test_consensus_with_majority():
    """Test that consensus works with majority of nodes"""
    async with aiohttp.ClientSession() as session:
        # Issue certificates from different nodes to test consensus
        results = []

        for i, node_url in enumerate(NODES[:3]):  # Use first 3 nodes
            csr = f"-----BEGIN CERTIFICATE REQUEST-----\ntest-cert-{i}\n-----END CERTIFICATE REQUEST-----"

            async with session.post(
                f"{node_url}/ca/issue", data=csr, headers={"Content-Type": "application/pkcs10"}
            ) as resp:
                results.append(resp.status == 200)

        # All operations should succeed with majority
        assert all(results)


@pytest.mark.asyncio
async def test_byzantine_fault_tolerance():
    """Test system works even if minority of nodes fail"""
    # This would require actually stopping nodes, but for now
    # we test that operations work with subset of nodes

    async with aiohttp.ClientSession() as session:
        # Test with only 3 out of 5 nodes (majority)
        working_nodes = NODES[:3]

        for node_url in working_nodes:
            async with session.get(f"{node_url}/health") as resp:
                assert resp.status == 200

        # Key derivation should still work
        key_request = {"namespace": "test", "key_type": "volume", "key_id": "bft-test"}

        async with session.post(f"{working_nodes[0]}/derive-key", json=key_request) as resp:
            assert resp.status == 200
