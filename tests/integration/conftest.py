"""
PyTest fixtures for Guardian integration tests.

This module provides fixtures for:
- Cluster pool management for parallel testing
- Test session tracking with dynamic log context

Uses shared fixtures from tests/conftest.py:
- guardian_config: Configuration
- worker_id: Worker identification
- worker_index: Numeric worker index
"""

import pytest
import requests
import sys
import time
import uuid
import queue
import threading
from pathlib import Path

# Ensure test utils are importable
parent_dir = Path(__file__).parent.parent
if str(parent_dir) not in sys.path:
    sys.path.insert(0, str(parent_dir))

from typing import Optional


# Global cluster pool (thread-safe queue)
_cluster_pool = queue.Queue()
_pool_initialized = threading.Lock()


def initialize_cluster_pool(worker_index: int):
    """
    Initialize cluster pool for this worker.

    Each worker gets 10 IPs for a single cluster:
    - Worker 0: 192.168.122.20-29 (10 IPs)
    - Worker 1: 192.168.122.30-39 (10 IPs)
    - Worker 2: 192.168.122.40-49 (10 IPs)

    Typically, 5 IPs are used for the main cluster, with 5 extra IPs
    available for tests that need to add additional peers (e.g., testing
    cluster expansion, adding learners, etc.).

    Args:
        worker_index: Index of current worker (0, 1, 2, ...)
    """
    with _pool_initialized:
        if _cluster_pool.empty():
            # Generate IP list for this worker
            base_octet = 20 + (worker_index * 10)
            cluster_ips = [f"192.168.122.{base_octet + i}" for i in range(10)]
            _cluster_pool.put(cluster_ips)
            print(f"Initialized worker-{worker_index} with IPs {cluster_ips[0]}-{cluster_ips[-1]}")


@pytest.fixture(scope="session", autouse=True)
def setup_cluster_pool(worker_index):
    """
    Auto-initialize cluster pool at start of test session.

    Uses worker_index from shared fixtures in tests/conftest.py

    Args:
        worker_index: Numeric worker index (0, 1, 2, ...)
    """
    initialize_cluster_pool(worker_index)


@pytest.fixture(scope="function")
def allocated_cluster(worker_id, worker_index):
    """
    Allocate a cluster from the pool for this test.
    Blocks until a cluster is available.

    Uses shared fixtures:
    - worker_id: For logging
    - worker_index: For pool initialization

    Usage:
        def test_something(allocated_cluster):
            cluster_ips = allocated_cluster
            # Use cluster_ips[:5] to access first 5 VMs

    Args:
        worker_id: Worker ID string (from shared fixture)
        worker_index: Worker numeric index (from shared fixture)

    Yields:
        list: List of IP addresses allocated to this cluster
    """
    initialize_cluster_pool(worker_index)

    print(f"[{worker_id}] Waiting for available cluster...")
    cluster_ips = _cluster_pool.get()  # Blocks until a cluster is available
    print(f"[{worker_id}] Acquired cluster with IPs {cluster_ips[0]}-{cluster_ips[-1]}")

    try:
        yield cluster_ips
    finally:
        # Return to pool
        _cluster_pool.put(cluster_ips)
        print(f"[{worker_id}] Released cluster")


def _set_log_context_sequential(ips, key, value, timeout=5):
    """
    Set log context on nodes sequentially (for integration tests without VMMonitor).

    Args:
        ips: List of IP addresses
        key: Log context key
        value: Log context value (or None to clear)
        timeout: Request timeout per node

    Returns:
        list: List of (ip, success, error) tuples
    """
    results = []
    for ip in ips:
        try:
            response = requests.post(
                f"http://{ip}:8443/logging/set-context",
                json={"key": key, "value": value},
                timeout=timeout,
            )
            response.raise_for_status()
            results.append((ip, True, None))
        except Exception as e:
            results.append((ip, False, str(e)))
    return results


@pytest.fixture(scope="function")
def test_session(request, allocated_cluster):
    """
    Manages test session with dynamic log context.

    Sets test-id and test-session-id on all Guardian nodes in the cluster,
    then clears them after the test completes.

    Usage:
        def test_something(test_session):
            session_id = test_session['test_session_id']
            test_name = test_session['test_name']
            cluster_ips = test_session['cluster_ips']
    """
    test_session_id = str(uuid.uuid4())
    test_name = request.node.name
    start_time = time.time()

    # Set log context on all nodes in cluster (first 5 IPs)
    cluster_ips = allocated_cluster[:5]

    # Set test-id (test name)
    print(f"Setting log context: test-id={test_name}")
    results = _set_log_context_sequential(cluster_ips, "test-id", test_name, timeout=5)
    failures = [(ip, err) for ip, success, err in results if not success]
    if failures:
        print(f"Warning: Failed to set test-id on {len(failures)} nodes: {failures}")

    # Set test-session-id
    results = _set_log_context_sequential(cluster_ips, "test-session-id", test_session_id, timeout=5)
    failures = [(ip, err) for ip, success, err in results if not success]
    if failures:
        print(f"Warning: Failed to set test-session-id on {len(failures)} nodes: {failures}")

    yield {
        "test_session_id": test_session_id,
        "test_name": test_name,
        "cluster_ips": allocated_cluster,
        "start_time": start_time,
    }

    # Clear log context (set to None)
    print(f"Clearing log context for test: {test_name}")
    _set_log_context_sequential(cluster_ips, "test-id", None, timeout=5)
    _set_log_context_sequential(cluster_ips, "test-session-id", None, timeout=5)
