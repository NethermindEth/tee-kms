"""
Production-grade VM monitoring service.
Tracks QEMU process state and service health with intelligent batch checking.

Design:
- Single SSH call per check interval (batch all VMs)
- Smart per-VM script rendering based on current status
- Simple state machine: (pid, state, ssh, health) → VMStatus
- Event-based wait_for_status (no polling)
"""

import atexit
import json
import logging
import shlex
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

logger = logging.getLogger("guardian.vm_monitor")


class VMStatus(Enum):
    """Simplified VM lifecycle states"""

    UNKNOWN = "unknown"  # Initial/error state
    STOPPED = "stopped"  # No process found
    BOOTING = "booting"  # Process up, waiting for SSH/health
    READY = "ready"  # Fully operational
    KILLED = "killed"  # VM killed


@dataclass
class VMState:
    """Minimal VM state container"""

    # Identity
    vm_id: str
    ip: str
    process_pattern: str

    # Optional checks
    ssh_port: Optional[int] = None
    health_url: Optional[str] = None

    # State (managed by monitor)
    status: VMStatus = VMStatus.UNKNOWN
    error_message: Optional[str] = None
    _status_changed: threading.Event = field(default_factory=threading.Event)

    # Check results (ephemeral)
    qemu_pid: Optional[int] = None
    process_state: Optional[str] = None  # R/S/Z/etc
    health_status: Optional[str] = None  # "healthy", "offline", "leader", "follower", etc.


class VMMonitor:
    """
    Background VM monitor with intelligent batch checking.

    Example:
        vms = [
            VMState(vm_id="VM-1", ip="192.168.122.20",
                    process_pattern="guardian-test-vm-0",
                    health_url="http://192.168.122.20:8443/health"),
        ]
        monitor = VMMonitor(config, vms, check_interval=2.0)
        monitor.start()
        monitor.wait_for_status(vms[0], VMStatus.READY, timeout=120)
    """

    def __init__(self, config: dict, vms: list[VMState], check_interval: float = 2.0, health_timeout: int = 3):
        self.config = config
        self.vms = vms
        self.check_interval = check_interval
        self.health_timeout = health_timeout

        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._atexit_registered = False

    def start(self):
        """Start background monitoring thread"""
        if self._running:
            return

        self._running = True
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._thread.start()

        if not self._atexit_registered:
            atexit.register(self.stop)
            self._atexit_registered = True

    def stop(self):
        """Stop monitoring thread"""
        self._running = False
        if self._thread:
            self._thread.join(timeout=5)

    def wait_for_status(self, vm: VMState, target_status: VMStatus, timeout: int = 120):
        """Wait for VM to reach target status (event-based, no polling)"""
        start_time = time.time()

        while time.time() - start_time < timeout:
            with self._lock:
                if vm.status == target_status:
                    elapsed = int(time.time() - start_time)
                    logger.info(f"✅ VM {vm.vm_id} reached {target_status.value} ({elapsed}s)")
                    return
                elif vm.status == VMStatus.KILLED:
                    raise Exception(f"VM {vm.vm_id} failed: {vm.error_message or 'unknown'}")

            remaining = timeout - (time.time() - start_time)
            vm._status_changed.wait(timeout=min(remaining, 2.0))
            vm._status_changed.clear()

        raise Exception(f"VM {vm.vm_id} timeout after {timeout}s (current: {vm.status.value})")

    def _monitor_loop(self):
        """Main monitoring loop"""
        try:
            while self._running:
                try:
                    with self._lock:
                        self._check_all_vms()
                except Exception as e:
                    logger.error(f"Monitor error: {e}", exc_info=True)
                    for vm in self.vms:
                        vm.status = VMStatus.UNKNOWN

                time.sleep(self.check_interval)
        finally:
            logger.info("VM monitor stopped")

    def _check_all_vms(self):
        """Check all VMs with single batched SSH command"""
        from guardian_cli.utils import remote_execute

        # Render intelligent check script
        script = self._render_check_script()

        try:
            result = remote_execute(self.config, script, streaming=False, timeout=30, script_mode=True)
            if isinstance(result, int):
                raise RuntimeError("SSH command failed")

            # Parse JSON results
            check_data = json.loads(result.stdout)

            # Update each VM
            for i, vm in enumerate(self.vms):
                vm_result = check_data.get(str(i), {})
                self._update_vm_status(vm, vm_result)

        except Exception as e:
            logger.warning(f"Batch check failed: {e}")
            for vm in self.vms:
                vm.error_message = str(e)
                self._set_status(vm, VMStatus.UNKNOWN)

    def _render_check_script(self) -> str:
        """
        Generate intelligent batch check script using bash array.

        Strategy:
        - READY VMs: Fast path (health check only, fallback to process on failure)
        - Other VMs: Full check (process + SSH + health)
        - Use bash array to collect results, then join with commas
        """
        checks = []

        for i, vm in enumerate(self.vms):
            if vm.status == VMStatus.READY and vm.health_url:
                # Fast path: health-only check with fallback
                checks.append(self._render_health_check_with_fallback(vm, i))
            else:
                # Full check
                checks.append(self._render_full_check(vm, i))

        # Combine checks into script that populates bash array
        checks_joined = "\n\n".join(checks)

        return f"""
declare -a results
{checks_joined}

# Output JSON
printf '{{'
for i in "${{!results[@]}}"; do
  [ $i -eq 0 ] || printf ','
  printf '%s' "${{results[$i]}}"
done
printf '}}\\n'
"""

    def _render_health_check_with_fallback(self, vm: VMState, index: int) -> str:
        """Render fast-path health check with process fallback"""
        health_url = shlex.quote(vm.health_url or "")
        pattern = shlex.quote(vm.process_pattern)

        return f"""
# VM {index}: {vm.vm_id} (fast path)
if curl -sf {health_url} --max-time {self.health_timeout} 2>/dev/null | jq -e '.status == "healthy"' >/dev/null 2>&1; then
  results[{index}]='"{index}": {{"health": "healthy"}}'
else
  # Health failed, check process
  PID=$(pgrep -f {pattern} 2>/dev/null | head -1)
  if [ -n "$PID" ]; then
    STATE=$(awk '{{print $3}}' /proc/$PID/stat 2>/dev/null || echo "gone")
    results[{index}]=$(printf '"{index}": {{"pid": "%s", "state": "%s", "health": "offline"}}' "$PID" "$STATE")
  else
    results[{index}]='"{index}": {{"status": "stopped"}}'
  fi
fi""".strip()

    def _render_full_check(self, vm: VMState, index: int) -> str:
        """Render full check (process + SSH + health)"""
        pattern = shlex.quote(vm.process_pattern)

        script_parts = [f"# VM {index}: {vm.vm_id} (full check)"]
        script_parts.append(f"PID=$(pgrep -f {pattern} 2>/dev/null | head -1)")
        script_parts.append('if [ -n "$PID" ]; then')
        script_parts.append("  STATE=$(awk '{print $3}' /proc/$PID/stat 2>/dev/null || echo \"gone\")")

        # Optional SSH check
        if vm.ssh_port:
            script_parts.append(f'  SSH=$(nc -z -w1 {vm.ip} {vm.ssh_port} 2>/dev/null && echo "open" || echo "closed")')
        else:
            script_parts.append('  SSH="none"')

        # Optional health check
        if vm.health_url:
            health_url = shlex.quote(vm.health_url)
            script_parts.append(
                f'  HEALTH=$(curl -sf {health_url} --max-time {self.health_timeout} 2>/dev/null | jq -r .status 2>/dev/null || echo "offline")'
            )
        else:
            script_parts.append('  HEALTH="none"')

        # Store in array
        script_parts.append(
            f'  results[{index}]=$(printf \'"{index}": {{"pid": "%s", "state": "%s", "ssh": "%s", "health": "%s"}}\' '
            f'"$PID" "$STATE" "$SSH" "$HEALTH")'
        )
        script_parts.append("else")
        script_parts.append(f'  results[{index}]=\'"{index}": {{"status": "stopped"}}\'')
        script_parts.append("fi")

        return "\n".join(script_parts)

    def _update_vm_status(self, vm: VMState, check_result: dict):
        """
        Update VM status using simple state machine.

        Pattern matching: (pid, state, ssh, health) → VMStatus
        """
        # Fast path: health-only result (no pid/state means this was a health-only check)
        if "health" in check_result and check_result["health"] == "healthy" and "pid" not in check_result:
            self._set_status(vm, VMStatus.READY)
            vm.error_message = None
            vm.health_status = "healthy"
            return

        # Extract check results
        status = check_result.get("status")
        pid = check_result.get("pid")
        state = check_result.get("state")
        ssh = check_result.get("ssh")
        health = check_result.get("health")

        # Update ephemeral state
        vm.qemu_pid = int(pid) if pid and pid not in ("null", "none", "") else None
        vm.process_state = state if state not in ("null", "none", "gone", "") else None
        vm.health_status = health if health not in ("null", "none", "") else None

        # State machine: match (pid, state, ssh, health) → VMStatus
        match (vm.qemu_pid, vm.process_state, ssh, health):
            # No process
            case (None, _, _, _) | (_, None, _, _):
                if status == "stopped":
                    self._set_status(vm, VMStatus.STOPPED)
                else:
                    self._set_status(vm, VMStatus.UNKNOWN)

            # Process found
            case (pid, "Z", _, _):  # Zombie process
                self._set_status(vm, VMStatus.KILLED, "zombie process")

            case (pid, "R" | "S", _, "healthy"):  # Process running + health check passed
                self._set_status(vm, VMStatus.READY)
                vm.error_message = None

            case (pid, "R" | "S", "closed", _):  # Process running but SSH not ready
                self._set_status(vm, VMStatus.BOOTING, "SSH not ready")

            case (pid, "R" | "S", _, "offline"):  # Process running but health failing
                self._set_status(vm, VMStatus.BOOTING, "health not ready")

            case (pid, "R" | "S", "open", "none"):  # Process running, SSH ready, no health endpoint
                self._set_status(vm, VMStatus.READY)
                vm.error_message = None

            case (pid, "R" | "S", "none", "none"):  # Process running, no SSH/health checks configured
                self._set_status(vm, VMStatus.READY)
                vm.error_message = None

                self._set_status(vm, VMStatus.UNKNOWN, "no health or SSH check configured")

            case _:
                # Unusual state
                self._set_status(vm, VMStatus.UNKNOWN, f"state={state}, ssh={ssh}, health={health}")

    def _set_status(self, vm: VMState, new_status: VMStatus, reason: str = ""):
        """Set VM status with event signaling and logging"""
        if vm.status != new_status:
            logger.debug(f"VM {vm.vm_id}: {vm.status.value} → {new_status.value}" + (f" ({reason})" if reason else ""))
            vm.status = new_status
            vm._status_changed.set()

            if reason:
                vm.error_message = reason
