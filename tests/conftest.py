"""Shared pytest fixtures for Guardian tests."""

import sys
from pathlib import Path

import pytest

# Ensure guardian_cli is importable
parent_dir = Path(__file__).parent.parent
if str(parent_dir) not in sys.path:
    sys.path.insert(0, str(parent_dir))

from guardian_cli.utils import load_config
from guardian_cli.utils.vm_monitor import VMMonitor, VMState, VMStatus


@pytest.fixture(scope="session")
def guardian_config():
    """Guardian configuration from ~/.guardian/config.yaml"""
    return load_config()


@pytest.fixture(scope="session")
def worker_id(request):
    """Worker ID for pytest-xdist ('master' or 'gw0', 'gw1', etc.)"""
    if hasattr(request.config, "workerinput"):
        return request.config.workerinput["workerid"]
    return "master"


@pytest.fixture(scope="session")
def worker_index(worker_id):
    """Numeric worker index (0 for master/gw0, 1 for gw1, etc.)"""
    if worker_id == "master" or worker_id == "gw0":
        return 0
    return int(worker_id[2:])


def pytest_addoption(parser):
    """Add custom pytest command-line options"""
    parser.addoption("--num-clusters", default="1", help="Number of clusters per worker")


def pytest_configure(config):
    """Configure pytest with custom markers"""
    config.addinivalue_line("markers", "integration: Integration tests")
    config.addinivalue_line("markers", "bootstrap: Bootstrap tests")
    config.addinivalue_line("markers", "chaos: Chaos tests")
