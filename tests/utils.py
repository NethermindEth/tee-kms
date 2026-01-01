"""Bootstrap test utilities."""

import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

import requests

from guardian_cli.utils.vm_monitor import VMMonitor, VMState, VMStatus


def launch_vms(targets: list) -> None:
    """Launch VMs concurrently. Raises on failure."""

    def launch(target):
        r = subprocess.run(["guardian", "vm", "launch", "-t", str(target)], capture_output=True, text=True)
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
