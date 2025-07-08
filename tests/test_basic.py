"""
Basic functionality tests for TEE-KMS

Simple, direct tests that verify core functionality works.
"""

import asyncio
import aiohttp
import pytest

# Test configuration - simple environment variables
NODES = [
    "http://192.168.100.10:8443",
    "http://192.168.100.11:8443",
    "http://192.168.100.12:8443",
]


@pytest.mark.asyncio
async def test_all_nodes_healthy():
    """Test that all nodes report healthy status"""
    async with aiohttp.ClientSession() as session:
        for node_url in NODES:
            async with session.get(f"{node_url}/health") as resp:
                assert resp.status == 200
                data = await resp.json()
                assert data["status"] == "healthy"


@pytest.mark.asyncio
async def test_attestation_generation():
    """Test attestation generation"""
    async with aiohttp.ClientSession() as session:
        challenge = "test_challenge_123"

        async with session.post(f"{NODES[0]}/attest", json={"challenge": challenge}) as resp:
            assert resp.status == 200
            data = await resp.json()
            assert "quote" in data
            assert "rtmr_state" in data


@pytest.mark.asyncio
async def test_key_derivation():
    """Test key derivation works consistently"""
    async with aiohttp.ClientSession() as session:
        key_request = {"namespace": "test", "key_type": "volume", "key_id": "test-key-1"}

        # Derive same key from multiple nodes
        keys = []
        for node_url in NODES:
            async with session.post(f"{node_url}/derive-key", json=key_request) as resp:
                assert resp.status == 200
                data = await resp.json()
                keys.append(data["key"])

        # All keys should be identical
        assert len(set(keys)) == 1


@pytest.mark.asyncio
async def test_certificate_issuance():
    """Test certificate issuance"""
    async with aiohttp.ClientSession() as session:
        csr = "-----BEGIN CERTIFICATE REQUEST-----\nMIICWjCCAUICAQAwFTETMBEGA1UEAwwKdGVzdC1jZXJ0\n-----END CERTIFICATE REQUEST-----"

        async with session.post(
            f"{NODES[0]}/ca/issue", data=csr, headers={"Content-Type": "application/pkcs10"}
        ) as resp:
            assert resp.status == 200
            data = await resp.json()
            assert "certificate" in data
            assert "serial_number" in data
