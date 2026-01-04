"""Shared pytest fixtures for Guardian tests.

Cluster allocation is handled by the guardian CLI before pytest runs.
Tests receive cluster IDs via --cluster-ids parameter and use the
corresponding IP ranges.

Cluster mapping:
    Cluster 0: 192.168.122.20-29
    Cluster 1: 192.168.122.30-39
    ...
    Cluster 9: 192.168.122.110-119

Measurement flow:
    1. Guardian CLI extracts measurements to global cache:
       /tmp/guardian-rtmr-cache/{boot_img_hash}/measurements.txt
    2. `guardian vm read-measurements` reads from cache based on workspace's boot.img
    3. configure_all_registries fixture configures registry backends

Registry backends (Docker IPs):
    registry-cluster-0: 172.20.0.10
    registry-cluster-1: 172.20.0.11
    ...
    registry-cluster-9: 172.20.0.19
"""

import re
import subprocess
import sys
from pathlib import Path
from typing import Generator

import pytest
import requests

# Ensure guardian_cli is importable
parent_dir = Path(__file__).parent.parent
if str(parent_dir) not in sys.path:
    sys.path.insert(0, str(parent_dir))

from guardian_cli.utils import load_config
from guardian_cli.utils.cluster import registry_backend_url
from guardian_cli.utils.vm_monitor import VMMonitor, VMState, VMStatus


def parse_tdx_info_output(text: str) -> dict[str, str]:
    """Parse tdx-info output to extract RTMR values."""
    measurements = {}
    pattern = r"RTMR\[(\d)\]:\s*([0-9a-fA-F]+)"
    for match in re.finditer(pattern, text):
        index = match.group(1)
        value = match.group(2).lower()
        measurements[f"rtmr{index}"] = value
    if len(measurements) != 4:
        raise ValueError(f"Expected 4 RTMRs, found {len(measurements)}")
    return measurements


def pytest_addoption(parser):
    """Add custom pytest command-line options."""
    parser.addoption(
        "--cluster-ids",
        default="0",
        help="Comma-separated cluster IDs allocated by guardian CLI (e.g., '0' or '0,1,2')",
    )


def pytest_configure(config):
    """Configure pytest with custom markers."""
    config.addinivalue_line("markers", "integration: Integration tests")
    config.addinivalue_line("markers", "bootstrap: Bootstrap tests")
    config.addinivalue_line("markers", "chaos: Chaos tests")


@pytest.fixture(scope="session")
def guardian_config():
    """Guardian configuration from ~/.guardian/config.yaml."""
    return load_config()


@pytest.fixture(scope="session")
def cluster_ids(request) -> list[int]:
    """
    List of cluster IDs allocated for this test session.

    Passed via --cluster-ids parameter from the guardian CLI.
    The CLI handles lock acquisition before pytest runs.

    Returns:
        List of cluster IDs (e.g., [0] or [0, 1, 2])
    """
    ids_str = request.config.getoption("--cluster-ids")
    return [int(x.strip()) for x in ids_str.split(",")]


@pytest.fixture(scope="session")
def cluster_id(cluster_ids) -> int:
    """
    Primary cluster ID for tests that only need one cluster.

    Returns:
        First cluster ID from the allocated list
    """
    return cluster_ids[0]


def cluster_id_to_ips(cluster_id: int) -> list[str]:
    """
    Convert a cluster ID to its IP range.

    Cluster 0: 192.168.122.20-29
    Cluster 1: 192.168.122.30-39
    ...
    Cluster 9: 192.168.122.110-119

    Note: This is a local copy for use in conftest.py. The canonical
    implementation is in guardian_cli.utils.cluster.
    """
    if cluster_id < 0 or cluster_id > 9:
        raise ValueError(f"cluster_id must be 0-9, got {cluster_id}")

    base_octet = 20 + (cluster_id * 10)
    return [f"192.168.122.{base_octet + i}" for i in range(10)]


@pytest.fixture(scope="session")
def cluster_ips(cluster_id) -> list[str]:
    """
    IP addresses for the primary test cluster.

    Returns 10 IPs based on the cluster_id:
        Cluster 0: 192.168.122.20-29
        Cluster 1: 192.168.122.30-39
        etc.

    Tests can use first 5 for registry nodes, last 5 for gossip nodes.
    """
    return cluster_id_to_ips(cluster_id)


@pytest.fixture(scope="session")
def all_cluster_ips(cluster_ids) -> dict[int, list[str]]:
    """
    IP addresses for all allocated clusters.

    Returns:
        Dict mapping cluster_id -> list of 10 IPs
    """
    return {cid: cluster_id_to_ips(cid) for cid in cluster_ids}


@pytest.fixture(scope="session")
def registry_ips(cluster_ips) -> list[str]:
    """First 5 IPs of the cluster (registry/bootstrap nodes)."""
    return cluster_ips[:5]


@pytest.fixture(scope="session")
def gossip_ips(cluster_ips) -> list[str]:
    """Last 5 IPs of the cluster (gossip-only nodes)."""
    return cluster_ips[5:]


@pytest.fixture(scope="session")
def measurements() -> dict[str, str]:
    """
    Load TDX measurements from global cache via guardian CLI.

    The CLI computes the boot.img hash and reads from:
        /tmp/guardian-rtmr-cache/{hash}/measurements.txt

    This is workspace-aware - it uses the current workspace's boot.img
    to determine which cached measurements to return.

    Returns:
        Dict with rtmr0, rtmr1, rtmr2, rtmr3 keys
    """
    proc = subprocess.run(
        ["guardian", "vm", "read-measurements"],
        capture_output=True,
        text=True,
        check=True,
    )

    return parse_tdx_info_output(proc.stdout)


@pytest.fixture(scope="session")
def registry_backend(cluster_id) -> str:
    """
    URL of the registry backend for the primary cluster.

    Uses fixed Docker IPs (accessible via sshuttle tunnel):
        Cluster 0: http://172.20.0.10:9000
        Cluster 1: http://172.20.0.11:9000
        etc.
    """
    return registry_backend_url(cluster_id)


@pytest.fixture(scope="session", autouse=True)
def configure_all_registries(cluster_ids, measurements, all_cluster_ips) -> Generator[None, None, None]:
    """
    Configure registry backends for all allocated clusters.

    This is an autouse fixture that runs once per session:
    1. On setup: Configure each registry with measurements and bootstrap nodes
    2. On teardown: Clear all registries

    All clusters use the same measurements (from the current workspace's boot.img).
    """
    # Configure each cluster's registry with the same measurements
    for cid in cluster_ids:
        cluster_ips = all_cluster_ips[cid]
        bootstrap_ips = cluster_ips[:5]  # First 5 IPs are bootstrap nodes

        url = registry_backend_url(cid)
        payload = {
            "namespace": "guardian",
            "measurements": [
                {
                    "rtmr0": measurements["rtmr0"],
                    "rtmr1": measurements["rtmr1"],
                    "rtmr2": measurements["rtmr2"],
                    "rtmr3": measurements["rtmr3"],
                    "revoked": False,
                    "description": f"Cluster {cid} test measurement",
                }
            ],
            "nodes": [{"ip_address": ip, "raft_port": 8444, "api_port": 8443} for ip in bootstrap_ips],
        }

        response = requests.post(f"{url}/config", json=payload, timeout=10)
        response.raise_for_status()

    yield

    # Cleanup: clear all registries
    for cid in cluster_ids:
        url = registry_backend_url(cid)
        try:
            requests.delete(f"{url}/config", timeout=10)
        except Exception:
            pass  # Best effort cleanup


@pytest.fixture
def restore_registry(cluster_id, measurements, cluster_ips):
    """
    Fixture that restores the registry to its original state after a test.

    Use this in tests that modify the registry configuration.

    Example:
        def test_something(restore_registry, registry_backend):
            # Modify registry...
            requests.delete(f"{registry_backend}/config")
            # Test behavior with empty registry...
            # restore_registry will restore it after test
    """
    yield

    # Restore original configuration
    bootstrap_ips = cluster_ips[:5]
    url = registry_backend_url(cluster_id)
    payload = {
        "namespace": "guardian",
        "measurements": [
            {
                "rtmr0": measurements["rtmr0"],
                "rtmr1": measurements["rtmr1"],
                "rtmr2": measurements["rtmr2"],
                "rtmr3": measurements["rtmr3"],
                "revoked": False,
                "description": f"Cluster {cluster_id} test measurement (restored)",
            }
        ],
        "nodes": [{"ip_address": ip, "raft_port": 8444, "api_port": 8443} for ip in bootstrap_ips],
    }

    try:
        requests.post(f"{url}/config", json=payload, timeout=10)
    except Exception:
        pass  # Best effort restoration
