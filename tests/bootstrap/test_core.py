"""Bootstrap tests for cluster initialization and RAFT setup."""

import pytest
import requests

from tests.utils import launch_vms, create_monitor, wait_for_ready, kill_vms, set_log_context
from guardian_cli.utils.vm_monitor import VMStatus


@pytest.mark.bootstrap
def test_cluster_bootstrap(cluster_ips):
    """5-node cluster forms from scratch."""
    test_ips = cluster_ips[:5]

    kill_vms(cluster_ips)
    launch_vms(test_ips)

    monitor = create_monitor(test_ips)
    try:
        set_log_context(test_ips, "test-id", "test_cluster_bootstrap", monitor)
        wait_for_ready(monitor)
    finally:
        monitor.stop()
