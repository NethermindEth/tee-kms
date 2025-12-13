"""
PyTest fixtures for Guardian integration tests

This module provides fixtures for:
- Measurement registry service (Docker container)
- Multi-node Guardian cluster
- Test data population
"""

import pytest
import docker
import requests
import time
import json
import subprocess
from typing import List, Dict


@pytest.fixture(scope="session")
def measurement_registry():
    """
    Launch measurement registry container for testing

    This fixture:
    1. Starts Docker container with registry service
    2. Waits for service to be healthy
    3. Yields registry URL to tests
    4. Cleans up container after tests

    The registry is critical for attestation-based cluster admission.
    Nodes must have measurements in this registry to join the cluster.
    """
    client = docker.from_env()

    # Check if already running
    try:
        container = client.containers.get("guardian-registry-test")
        if container.status == "running":
            print("\n✅ Measurement registry already running")
            yield "http://localhost:9000"
            return
    except docker.errors.NotFound:
        pass

    # Launch new container
    print("\n🚀 Starting measurement registry...")
    try:
        container = client.containers.run(
            "guardian-measurement-registry:latest",
            ports={"9000/tcp": 9000},
            detach=True,
            remove=True,
            name="guardian-registry-test",
        )
    except docker.errors.ImageNotFound:
        pytest.fail(
            "Docker image 'guardian-measurement-registry:latest' not found.\n"
            "Build it first: cd measurement-registry && docker build -t guardian-measurement-registry:latest ."
        )

    # Wait for ready (with timeout)
    for i in range(30):
        try:
            resp = requests.get("http://localhost:9000/health", timeout=1)
            if resp.status_code == 200:
                print("✅ Measurement registry ready")
                break
        except:
            time.sleep(1)
    else:
        container.stop()
        pytest.fail("Measurement registry failed to start within 30 seconds")

    yield "http://localhost:9000"

    # Cleanup
    print("\n🧹 Stopping measurement registry...")
    try:
        container.stop()
    except:
        pass


@pytest.fixture(scope="session")
def populated_registry(measurement_registry):
    """
    Populate registry with test measurements

    This fixture adds trusted TDX measurements to the registry.
    In production, these would be extracted from actual built VMs.
    For testing, we use placeholder values that match test expectations.

    Security Note: Only nodes with measurements in this registry
    can pass attestation verification and join the Guardian cluster.
    """
    print("\n📝 Populating measurement registry...")

    # TODO: Replace with actual measurements from built VMs
    # Extract real measurements using:
    #   guardian vm ssh node1 "cd /sys/kernel/config/tsm/report && ..."

    test_measurements = [
        {
            "measurement_hash": "test_measurement_placeholder",
            "description": "NixOS Guardian Test VM v1.0",
            "rtmr_values": {
                "rtmr0": "0" * 96,  # Placeholder: 48 bytes = 96 hex chars
                "rtmr1": "0" * 96,
                "rtmr2": "0" * 96,
                "rtmr3": "0" * 96,
            },
            "tcb_status_required": "UpToDate",
            "tags": ["test", "v1.0.0", "development"],
        }
    ]

    # Add measurements to registry
    for measurement in test_measurements:
        resp = requests.post(f"{measurement_registry}/measurements/guardian-cluster", json=measurement)
        if resp.status_code == 200:
            print(f"  ✓ Added: {measurement['description']}")
        elif resp.status_code == 409:
            print(f"  ⚠ Already exists: {measurement['description']}")
        else:
            pytest.fail(f"Failed to add measurement: {resp.status_code} - {resp.text}")

    print(f"✅ Registry populated with {len(test_measurements)} measurements")

    return measurement_registry


@pytest.fixture(scope="session")
def guardian_cluster(measurement_registry, populated_registry):
    """
    Launch 5-node Guardian cluster

    This fixture:
    1. Ensures measurement registry is running and populated
    2. Launches 5 VMs via guardian CLI
    3. Waits for cluster to be healthy
    4. Yields node URLs to tests
    5. Cleans up cluster after tests

    Network Configuration:
    - Node 1: 192.168.122.20:8443 (test VMs start at .20)
    - Node 2: 192.168.122.21:8443
    - Node 3: 192.168.122.22:8443
    - Node 4: 192.168.122.23:8443
    - Node 5: 192.168.122.24:8443

    SSH Tunnels (for accessing VMs from laptop):
    - localhost:10001 → 192.168.122.20:22 (Node 1)
    - localhost:10002 → 192.168.122.21:22 (Node 2)
    - localhost:10003 → 192.168.122.22:22 (Node 3)
    - localhost:10004 → 192.168.122.23:22 (Node 4)
    - localhost:10005 → 192.168.122.24:22 (Node 5)

    Note: Nodes will query the measurement registry during bootstrap
    to verify each other's attestations before admitting to cluster.
    """
    print("\n🚀 Launching Guardian cluster...")

    # Kill any existing test VMs first
    print("🧹 Cleaning up any existing test VMs...")
    subprocess.run(["uv", "run", "guardian", "cluster", "kill", "--vm-type", "test"], capture_output=True)
    time.sleep(2)

    # Launch cluster via CLI
    result = subprocess.run(
        ["uv", "run", "guardian", "cluster", "launch", "--nodes", "5", "--vm-type", "test"],
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        pytest.fail(f"Failed to launch cluster:\n{result.stderr}\n{result.stdout}")

    print(result.stdout)

    # Node URLs (test VMs start at 192.168.122.20)
    nodes = [f"http://192.168.122.{20 + i}:8443" for i in range(5)]

    print(f"✅ Cluster launched")
    print(f"   Nodes: {nodes}")

    # Wait for majority to be healthy
    wait_for_cluster_ready(nodes, min_healthy=3, timeout=120)

    yield nodes

    # Cleanup
    print("\n🧹 Stopping Guardian cluster...")
    subprocess.run(["uv", "run", "guardian", "cluster", "kill", "--vm-type", "test"], capture_output=True)


def wait_for_cluster_ready(nodes: List[str], min_healthy: int = 3, timeout: int = 120):
    """
    Wait for cluster to reach healthy state

    Args:
        nodes: List of node URLs
        min_healthy: Minimum number of healthy nodes required
        timeout: Maximum wait time in seconds
    """
    start_time = time.time()

    while time.time() - start_time < timeout:
        healthy_count = 0

        for node_url in nodes:
            try:
                resp = requests.get(f"{node_url}/health", timeout=5)
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("status") == "healthy":
                        healthy_count += 1
            except:
                pass

        if healthy_count >= min_healthy:
            print(f"✅ Cluster ready ({healthy_count}/{len(nodes)} nodes healthy)")
            return

        time.sleep(2)

    raise Exception(
        f"Cluster failed to become ready within {timeout}s (needed {min_healthy} healthy nodes, got {healthy_count})"
    )


@pytest.fixture
def single_node():
    """
    Single node for basic functionality tests

    Uses the first test VM node.
    """
    return "http://192.168.122.20:8443"


@pytest.fixture(scope="session")
def ssh_tunnels():
    """
    Provide SSH tunnel information for accessing VMs from laptop

    Returns dict with tunnel mappings:
    {
        'node1': {'local_port': 10001, 'vm_ip': '192.168.122.20', 'vm_port': 22},
        'node2': {'local_port': 10002, 'vm_ip': '192.168.122.21', 'vm_port': 22},
        ...
    }

    To setup tunnels from laptop, run:
        guardian cluster tunnel --nodes 5

    Then tests can SSH to VMs:
        ssh -p 10001 root@localhost  # Node 1
        ssh -p 10002 root@localhost  # Node 2
        ...
    """
    tunnels = {}
    for i in range(5):
        tunnels[f"node{i + 1}"] = {
            "local_port": 10001 + i,
            "vm_ip": f"192.168.122.{20 + i}",
            "vm_port": 22,
        }
    return tunnels
