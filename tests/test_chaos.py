"""
Failure recovery tests for TEE Guardian

Chaos engineering tests that verify system resilience under failure conditions.
These tests simulate real failure scenarios and verify recovery.
"""

import requests
import subprocess
import time
import pytest

# 5-node cluster for failure testing
NODES = [
    "http://192.168.100.10:8443",
    "http://192.168.100.11:8443", 
    "http://192.168.100.12:8443",
    "http://192.168.100.13:8443",
    "http://192.168.100.14:8443",
]

NODE_NAMES = ["node1", "node2", "node3", "node4", "node5"]


def stop_vm(vm_name):
    """Stop a VM for failure testing"""
    result = subprocess.run(
        ["uv", "run", "guardian", "stop-vm", vm_name], 
        capture_output=True, 
        text=True
    )
    return result.returncode == 0


def start_vm(vm_name):
    """Start a VM after failure testing"""
    result = subprocess.run(
        ["uv", "run", "guardian", "launch-vm", vm_name], 
        capture_output=True, 
        text=True
    )
    return result.returncode == 0


def wait_for_node_ready(node_url, timeout=60):
    """Wait for node to be ready and healthy"""
    start_time = time.time()
    while time.time() - start_time < timeout:
        try:
            response = requests.get(f"{node_url}/health", timeout=5)
            if response.status_code == 200:
                data = response.json()
                if data["status"] == "healthy":
                    return True
        except requests.RequestException:
            pass
        time.sleep(2)
    return False


def test_single_node_failure_recovery():
    """Cluster continues operating when 1 node fails"""
    # Verify cluster is initially healthy
    healthy_nodes = []
    for node_url in NODES:
        try:
            response = requests.get(f"{node_url}/health", timeout=5)
            if response.status_code == 200:
                healthy_nodes.append(node_url)
        except requests.RequestException:
            pass
    
    assert len(healthy_nodes) >= 4, "Need at least 4 healthy nodes to start test"
    
    # Stop one node (node2)
    assert stop_vm("node2"), "Failed to stop node2"
    time.sleep(10)  # Wait for failure detection
    
    # Cluster should still work with remaining nodes
    key_request = {
        "namespace": "chaos", 
        "key_type": "volume", 
        "key_id": "single-failure-test"
    }
    
    # Try key derivation on remaining nodes
    success = False
    for i, node_url in enumerate(NODES):
        if i == 1:  # Skip node2 (index 1)
            continue
            
        try:
            response = requests.post(
                f"{node_url}/derive-key", 
                json=key_request, 
                timeout=15
            )
            if response.status_code == 200:
                success = True
                break
        except requests.RequestException:
            continue
    
    assert success, "Cluster should survive single node failure"
    
    # Restart the failed node
    assert start_vm("node2"), "Failed to restart node2"
    
    # Wait for node to rejoin cluster
    assert wait_for_node_ready(NODES[1]), "Node2 failed to rejoin cluster"


def test_minority_partition_tolerance():
    """Cluster survives minority network partition"""
    # Stop 2 nodes (minority in 5-node cluster)
    assert stop_vm("node4"), "Failed to stop node4"
    assert stop_vm("node5"), "Failed to stop node5"
    time.sleep(5)  # Wait for partition detection
    
    # Majority (3 nodes) should still work
    key_request = {
        "namespace": "chaos", 
        "key_type": "volume", 
        "key_id": "partition-tolerance-test"
    }
    
    # Test key derivation on majority partition
    response = requests.post(
        f"{NODES[0]}/derive-key", 
        json=key_request, 
        timeout=20
    )
    assert response.status_code == 200, "Majority partition should continue operating"
    
    # Test certificate issuance on majority partition
    csr = """-----BEGIN CERTIFICATE REQUEST-----
MIICWjCCAUICAQAwGjEYMBYGA1UEAwwPcGFydGl0aW9uLXRlc3QwggEiMA0GCSqG
SIb3DQEBAQUAA4IBDwAwggEKAoIBAQDXYZ1234567890abcdefghijklmnop
-----END CERTIFICATE REQUEST-----"""
    
    cert_response = requests.post(
        f"{NODES[0]}/ca/issue", 
        data=csr, 
        headers={"Content-Type": "application/pkcs10"},
        timeout=20
    )
    assert cert_response.status_code == 200, "CA should work in majority partition"
    
    # Recover from partition
    assert start_vm("node4"), "Failed to restart node4"
    assert start_vm("node5"), "Failed to restart node5"
    
    # Wait for nodes to rejoin
    assert wait_for_node_ready(NODES[3]), "Node4 failed to rejoin"
    assert wait_for_node_ready(NODES[4]), "Node5 failed to rejoin"


def test_failed_node_rejoin():
    """Failed nodes successfully rejoin cluster"""
    # Stop a node
    assert stop_vm("node3"), "Failed to stop node3"
    time.sleep(5)
    
    # Perform some operations while node is down
    operations = []
    for i in range(3):
        key_request = {
            "namespace": "rejoin_test", 
            "key_type": "volume", 
            "key_id": f"rejoin-key-{i}"
        }
        
        response = requests.post(
            f"{NODES[0]}/derive-key", 
            json=key_request, 
            timeout=10
        )
        if response.status_code == 200:
            operations.append(key_request)
    
    assert len(operations) > 0, "Should be able to perform operations with node down"
    
    # Restart the node
    assert start_vm("node3"), "Failed to restart node3"
    
    # Wait for node to fully rejoin
    assert wait_for_node_ready(NODES[2]), "Node3 failed to rejoin cluster"
    time.sleep(10)  # Additional time for state synchronization
    
    # Verify rejoined node can perform operations
    test_key_request = {
        "namespace": "rejoin_test", 
        "key_type": "volume", 
        "key_id": "post-rejoin-test"
    }
    
    response = requests.post(
        f"{NODES[2]}/derive-key", 
        json=test_key_request, 
        timeout=15
    )
    assert response.status_code == 200, "Rejoined node should be fully functional"
    
    # Verify rejoined node has consistent state
    for operation in operations:
        response = requests.post(
            f"{NODES[2]}/derive-key", 
            json=operation, 
            timeout=10
        )
        assert response.status_code == 200, "Rejoined node should have consistent state"


def test_cascading_failure_recovery():
    """System recovers from cascading failures"""
    # Stop 2 nodes sequentially (simulating cascading failure)
    assert stop_vm("node4"), "Failed to stop node4"
    time.sleep(3)
    assert stop_vm("node5"), "Failed to stop node5"
    time.sleep(5)
    
    # Verify majority still works
    response = requests.get(f"{NODES[0]}/health", timeout=10)
    assert response.status_code == 200
    
    health_data = response.json()
    assert health_data["status"] == "healthy"
    
    # Restart nodes one by one
    assert start_vm("node4"), "Failed to restart node4"
    time.sleep(5)
    
    assert start_vm("node5"), "Failed to restart node5"
    
    # Wait for full cluster recovery
    recovered_nodes = 0
    for node_url in NODES:
        if wait_for_node_ready(node_url, timeout=30):
            recovered_nodes += 1
    
    assert recovered_nodes >= 4, "At least 4 nodes should recover from cascading failure"


def test_split_brain_prevention():
    """System prevents split-brain scenarios"""
    # This test simulates a network partition that could cause split-brain
    # Stop 2 nodes to create potential 3-2 split
    assert stop_vm("node4"), "Failed to stop node4"
    assert stop_vm("node5"), "Failed to stop node5"
    time.sleep(5)
    
    # Majority partition (nodes 1,2,3) should continue operating
    majority_response = requests.get(f"{NODES[0]}/health", timeout=10)
    assert majority_response.status_code == 200
    
    majority_health = majority_response.json()
    assert majority_health["status"] == "healthy"
    assert majority_health.get("cluster_size", 0) >= 3
    
    # Restart minority nodes
    assert start_vm("node4"), "Failed to restart node4"
    assert start_vm("node5"), "Failed to restart node5"
    
    # Wait for cluster to reunify
    time.sleep(15)
    
    # Verify all nodes agree on cluster state (no split-brain)
    cluster_states = []
    for node_url in NODES:
        try:
            response = requests.get(f"{node_url}/health", timeout=5)
            if response.status_code == 200:
                health_data = response.json()
                cluster_states.append({
                    "cluster_size": health_data.get("cluster_size", 0),
                    "leader": health_data.get("consensus_leader", "unknown")
                })
        except requests.RequestException:
            pass
    
    # All healthy nodes should agree on cluster size and leader
    if len(cluster_states) >= 3:
        cluster_sizes = [s["cluster_size"] for s in cluster_states]
        leaders = [s["leader"] for s in cluster_states]
        
        assert len(set(cluster_sizes)) == 1, "All nodes should agree on cluster size"
        assert len(set(leaders)) == 1, "All nodes should agree on leader (no split-brain)"
