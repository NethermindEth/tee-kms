import pytest
import sys
from pathlib import Path

# Ensure test utils are importable
parent_dir = Path(__file__).parent.parent
if str(parent_dir) not in sys.path:
    sys.path.insert(0, str(parent_dir))


@pytest.fixture(scope="function")
def cluster_ips(worker_index):
    """
    Provides IP addresses for bootstrap tests.

    Each worker gets 10 IP addresses allocated for testing.
    Tests can use any subset of these IPs for their VMs.

    Args:
        worker_index: Numeric worker index (0, 1, 2, ...)

    Returns:
        list: List of 10 IP addresses allocated to this worker

    IP Allocation:
        Worker 0: 192.168.122.20-29
        Worker 1: 192.168.122.30-39
        Worker 2: 192.168.122.40-49

    Usage:
        @pytest.mark.bootstrap
        def test_something(cluster_ips):
            # Use first 5 IPs for a 5-node cluster
            test_ips = cluster_ips[:5]
            launch_vms([20, 21, 22, 23, 24])  # Or use octets from IPs
    """
    base_octet = 20 + (worker_index * 10)
    return [f"192.168.122.{base_octet + i}" for i in range(10)]
