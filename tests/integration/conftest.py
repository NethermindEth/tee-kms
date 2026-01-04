"""
PyTest fixtures for Guardian integration tests.

Integration tests operate on an already-running cluster. They use network
isolation (disconnect/reconnect) to test behavior, not VM lifecycle changes.

Key fixtures:
- setup_log_context: Auto-use fixture that sets test-id log context on all nodes
- cluster_logs: Log streaming for behavioral verification
- create_vm_monitor: Factory for creating VMMonitors

Uses shared fixtures from tests/conftest.py:
- cluster_ips: IP addresses allocated to this worker
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Generator

import pytest

from tests.helpers import create_monitor, set_test_context
from tests.utils.cluster_logs import ClusterLogs
from tests.utils.openobserve import OpenObserveClient

if TYPE_CHECKING:
    from guardian_cli.utils.vm_monitor import VMMonitor


@pytest.fixture(scope="function", autouse=True)
def setup_log_context(request, cluster_ips, cluster_logs: ClusterLogs):
    """
    Auto-use fixture that sets log context on cluster nodes before each test.

    Integration tests assume the cluster is already running, so this runs
    immediately at test start to ensure logs are correlated by test-id.

    This fixture has priority by being listed first in conftest.py and using
    autouse=True. It depends on cluster_logs to get the test_id.
    """
    test_ips = cluster_ips[:5]
    set_test_context(test_ips, cluster_logs.test_id, timeout=60)
    yield


@pytest.fixture(scope="function")
def create_vm_monitor(request):
    """
    Factory fixture that returns a function to create VMMonitors.

    The test specifies which IPs to monitor. The monitor is automatically
    stopped when the test completes.

    Usage:
        def test_something(cluster_ips, create_vm_monitor):
            test_ips = cluster_ips[:5]
            monitor = create_vm_monitor(test_ips)
            # monitor.start() is called automatically
            # Use monitor...
            # monitor.stop() called automatically on test cleanup

        def test_subset(cluster_ips, create_vm_monitor):
            # Monitor only 3 nodes
            monitor = create_vm_monitor(cluster_ips[:3])
            ...
    """
    monitors: list[VMMonitor] = []

    def _create(ips: list[str], check_interval: float = 2.0) -> VMMonitor:
        monitor = create_monitor(ips, check_interval=check_interval)
        monitors.append(monitor)
        return monitor

    yield _create

    # Cleanup: stop all monitors created during this test
    for monitor in monitors:
        try:
            monitor.stop()
        except Exception:
            pass


@pytest.fixture(scope="function")
def cluster_logs(request, cluster_ips) -> Generator[ClusterLogs, None, None]:
    """
    Provides log streaming for cluster integration tests.

    - Automatically starts streaming filtered by test name (test-id)
    - Fails immediately if OpenObserve is unavailable
    - Provides wait_for_pattern() for behavioral verification

    Usage:
        def test_leader_election(cluster_ips, create_vm_monitor, cluster_logs):
            # Log context is set automatically by setup_log_context fixture

            # Wait for all nodes to log a pattern
            cluster_logs.wait_for_pattern(
                r"Cluster bootstrap successful|Joined cluster",
                match_all=[{"host_id": ip} for ip in cluster_ips[:5]],
                timeout=120
            )

            # Check for unexpected errors
            errors = cluster_logs.get_logs(level="ERROR")
            assert not errors, f"Unexpected errors: {errors}"
    """
    test_name = request.node.name

    logs = ClusterLogs(
        test_id=test_name,
        cluster_ips=cluster_ips,
    )
    logs.start()  # Raises ConnectionError if OpenObserve unavailable

    yield logs

    logs.stop()


@pytest.fixture(scope="session")
def openobserve_client():
    """
    OpenObserve client for direct log queries.

    Usage:
        def test_something(openobserve_client):
            logs = openobserve_client.query(
                start_time=datetime.now(timezone.utc) - timedelta(minutes=5),
                test_id="my_test",
            )
    """
    return OpenObserveClient()
