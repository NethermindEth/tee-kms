"""Bootstrap test utilities."""

from __future__ import annotations

import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TypedDict

import requests

from guardian_cli.utils.vm_monitor import VMMonitor, VMState, VMStatus


class HealthResponse(TypedDict):
    """Guardian /health endpoint response."""

    node_id: int
    status: str
    term: int
    cluster_size: int
    trusted_peers: list[int]


@dataclass
class ClusterState:
    """Snapshot of cluster health state."""

    health: dict[str, HealthResponse]  # ip -> health response
    leader_ip: str | None
    leader_count: int
    term: int | None  # None if inconsistent
    cluster_size: int | None  # None if inconsistent

    @property
    def is_healthy(self) -> bool:
        """Check if cluster is in a valid state."""
        return self.leader_count == 1 and self.term is not None and self.cluster_size is not None


def launch_vms(targets: list, memory: str = "8G", cpus: int = 4) -> None:
    """Launch VMs concurrently. Raises on failure.

    Args:
        targets: List of VM targets (IP addresses or octets)
        memory: Memory allocation per VM (default: 8G)
        cpus: Number of CPUs per VM (default: 4)
    """

    def launch(target):
        cmd = ["guardian", "vm", "launch", "-t", str(target), "--memory", memory, "--cpus", str(cpus)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        return target, r.returncode == 0, r.stderr

    with ThreadPoolExecutor(max_workers=len(targets)) as ex:
        results = list(ex.map(launch, targets))

    failures = [(t, err) for t, ok, err in results if not ok]
    if failures:
        raise RuntimeError(f"Failed to launch: {failures}")


def kill_vms(targets: list) -> None:
    """Kill VMs concurrently. Raises on failure."""

    def kill(target):
        r = subprocess.run(["guardian", "vm", "kill", "-t", str(target)], capture_output=True, text=True)
        return target, r.returncode == 0, r.stderr

    with ThreadPoolExecutor(max_workers=len(targets)) as ex:
        results = list(ex.map(kill, targets))

    failures = [(t, err) for t, ok, err in results if not ok]
    if failures:
        raise RuntimeError(f"Failed to kill: {failures}")


def create_monitor(ips: list[str], check_interval: float = 2.0) -> VMMonitor:
    """Create and start VMMonitor for given IPs."""
    vms = [VMState(vm_id=f"VM-{ip.split('.')[-1]}", ip=ip, health_url=f"http://{ip}:8443/health") for ip in ips]
    monitor = VMMonitor(vms, check_interval=check_interval)
    monitor.start()
    return monitor


def wait_for_ready(monitor: VMMonitor, timeout: int = 120) -> None:
    """Wait for all VMs to reach operational state (LEADER/FOLLOWER/CANDIDATE)."""
    operational = (VMStatus.LEADER, VMStatus.FOLLOWER, VMStatus.CANDIDATE)
    for vm in monitor.vms:
        monitor.wait_for_status(vm, operational, timeout=timeout)


def set_log_context(ips: str | list[str], key: str, value: str | None, monitor: VMMonitor, timeout: int = 60) -> None:
    """Set log context on Guardian nodes when API becomes available."""
    if isinstance(ips, str):
        ips = [ips]
    ip_to_vm = {vm.ip: vm for vm in monitor.vms if vm.ip in ips}
    if len(ip_to_vm) != len(ips):
        raise ValueError(f"Monitor missing IPs: {set(ips) - set(ip_to_vm)}")

    results: dict[str, tuple[bool, str | None]] = {}
    lock = threading.Lock()
    done = threading.Event()

    def set_context(ip: str, vm: VMState):
        try:
            # Wait for API to come online
            api_ready = (
                VMStatus.BOOTSTRAPPING,
                VMStatus.LEARNER,
                VMStatus.CANDIDATE,
                VMStatus.FOLLOWER,
                VMStatus.LEADER,
            )
            monitor.wait_for_status(vm, api_ready, timeout=timeout)

            # Set context via direct HTTP
            requests.post(
                f"http://{ip}:8443/logging/set-context",
                json={"key": key, "value": value},
                timeout=5,
            ).raise_for_status()

            with lock:
                results[ip] = (True, None)
        except Exception as e:
            with lock:
                results[ip] = (False, str(e))
        finally:
            with lock:
                if len(results) == len(ips):
                    done.set()

    threads = [threading.Thread(target=set_context, args=(ip, vm), daemon=True) for ip, vm in ip_to_vm.items()]
    for t in threads:
        t.start()

    if not done.wait(timeout=timeout):
        with lock:
            pending = set(ips) - set(results)
        raise TimeoutError(f"Timeout setting log context. Pending: {pending}")

    with lock:
        failures = [(ip, err) for ip, (ok, err) in results.items() if not ok]
    if failures:
        raise RuntimeError(f"Failed to set log context: {failures}")


def get_health(ip: str, timeout: int = 5) -> HealthResponse:
    """Get health status from a single node."""
    response = requests.get(f"http://{ip}:8443/health", timeout=timeout)
    response.raise_for_status()
    return response.json()


def get_cluster_state(ips: list[str], timeout: int = 5) -> ClusterState:
    """Get health from all nodes and compute cluster state."""
    health: dict[str, HealthResponse] = {}

    for ip in ips:
        try:
            health[ip] = get_health(ip, timeout)
        except Exception as e:
            raise RuntimeError(f"Failed to get health from {ip}: {e}") from e

    # Find leader(s)
    leaders = [ip for ip, h in health.items() if h["status"] == "LEADER"]
    leader_ip = leaders[0] if len(leaders) == 1 else None

    # Check term consistency
    terms = {h["term"] for h in health.values()}
    term = terms.pop() if len(terms) == 1 else None

    # Check cluster_size consistency
    sizes = {h["cluster_size"] for h in health.values()}
    cluster_size = sizes.pop() if len(sizes) == 1 else None

    return ClusterState(
        health=health,
        leader_ip=leader_ip,
        leader_count=len(leaders),
        term=term,
        cluster_size=cluster_size,
    )


def ip_to_node_id(ip: str) -> int:
    """Convert IP to node_id (full 32-bit integer, matching Rust implementation)."""
    parts = ip.split(".")
    return (int(parts[0]) << 24) | (int(parts[1]) << 16) | (int(parts[2]) << 8) | int(parts[3])


def _check_mutual_trust(ips: list[str], state: ClusterState) -> tuple[bool, str | None]:
    """
    Check if all nodes mutually trust each other.

    Returns:
        (True, None) if all nodes trust each other
        (False, error_message) if trust is incomplete
    """
    node_ids = {ip_to_node_id(ip) for ip in ips}

    for ip in ips:
        health = state.health[ip]
        my_id = health["node_id"]
        trusted = set(health["trusted_peers"])

        # Should trust all other nodes (not self)
        expected = node_ids - {my_id}
        missing = expected - trusted
        if missing:
            return False, f"Node {ip} (id={my_id}) missing trust for: {missing}"

    return True, None


def assert_mutual_trust(
    ips: list[str],
    state: ClusterState | None = None,
    timeout: float = 60.0,
    poll_interval: float = 2.0,
) -> ClusterState:
    """
    Assert all nodes mutually trust each other, with optional polling.

    If state is provided and trust check passes immediately, returns immediately.
    Otherwise, polls /health endpoints until mutual trust is established or timeout.

    Args:
        ips: List of node IPs that should mutually trust each other
        state: Optional pre-fetched ClusterState (if None, will fetch)
        timeout: Maximum seconds to wait for mutual trust (default: 60)
        poll_interval: Seconds between polls (default: 2)

    Returns:
        ClusterState when mutual trust is established

    Raises:
        AssertionError: If mutual trust not established within timeout
    """
    # Try with provided state first
    if state is not None:
        ok, err = _check_mutual_trust(ips, state)
        if ok:
            return state

    # Poll until success or timeout
    deadline = time.time() + timeout
    last_error: str | None = None

    while time.time() < deadline:
        try:
            current_state = get_cluster_state(ips)
            ok, err = _check_mutual_trust(ips, current_state)
            if ok:
                return current_state
            last_error = err
        except Exception as e:
            last_error = str(e)

        time.sleep(poll_interval)

    raise AssertionError(f"Timeout waiting for mutual trust: {last_error}")


def assert_single_leader(state: ClusterState) -> str:
    """Assert exactly one leader exists. Returns leader IP."""
    if state.leader_count == 0:
        statuses = {ip: h["status"] for ip, h in state.health.items()}
        raise AssertionError(f"No leader found. Statuses: {statuses}")
    if state.leader_count > 1:
        leaders = [ip for ip, h in state.health.items() if h["status"] == "LEADER"]
        raise AssertionError(f"Multiple leaders (split-brain): {leaders}")
    assert state.leader_ip is not None  # Guaranteed by leader_count == 1
    return state.leader_ip


def assert_consistent_term(state: ClusterState) -> int:
    """Assert all nodes have the same term. Returns the term."""
    if state.term is None:
        terms = {ip: h["term"] for ip, h in state.health.items()}
        raise AssertionError(f"Inconsistent terms: {terms}")
    return state.term


def assert_cluster_size(state: ClusterState, expected: int) -> None:
    """Assert all nodes agree on cluster size."""
    if state.cluster_size is None:
        sizes = {ip: h["cluster_size"] for ip, h in state.health.items()}
        raise AssertionError(f"Inconsistent cluster sizes: {sizes}")
    if state.cluster_size != expected:
        raise AssertionError(f"Expected cluster_size={expected}, got {state.cluster_size}")
