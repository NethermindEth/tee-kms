"""Reusable QEMU bridge networking and VM lifecycle management"""

from dataclasses import dataclass
from typing import Optional, List
import subprocess
import time


# Network Configuration
BRIDGE_NAME = "br0"
BRIDGE_NETWORK = "192.168.122.0/24"
BRIDGE_GATEWAY = "192.168.122.1"

# VM IP Allocation Strategy
DEV_VM_BASE = 10  # Dev VMs: 192.168.122.10-19
TEST_VM_BASE = 20  # Test VMs: 192.168.122.20-254


@dataclass
class VMConfig:
    """Configuration for a single QEMU VM"""

    vm_id: int  # Unique VM identifier
    vm_type: str  # "dev" or "test"
    name: str  # VM name (used in QEMU process name)
    mac_address: str  # MAC address for virtio-net
    ip_address: str  # Static IP on bridge
    guest_cid: int  # vsock CID for TDX attestation
    memory_mb: int = 16384  # RAM allocation
    cpus: int = 8  # vCPU count
    disk_path: str = ""  # Path to boot disk image
    bios_path: str = ""  # Path to OVMF firmware

    @property
    def qemu_name(self) -> str:
        """QEMU process name for pgrep/pkill"""
        return f"guardian-{self.vm_type}-vm-{self.vm_id}"

    @property
    def console_log(self) -> str:
        """Console log path"""
        return f"/tmp/{self.qemu_name}-console.log"


def allocate_vm_config(vm_id: int, vm_type: str, disk_path: str, bios_path: str) -> VMConfig:
    """Allocate network config for a new VM"""
    if vm_type == "dev":
        ip_base = DEV_VM_BASE
        name_prefix = "dev"
    elif vm_type == "test":
        ip_base = TEST_VM_BASE
        name_prefix = "test"
    else:
        raise ValueError(f"Invalid vm_type: {vm_type}, must be 'dev' or 'test'")

    ip_addr = f"192.168.122.{ip_base + vm_id}"
    mac = f"52:54:00:12:34:{ip_base + vm_id:02x}"
    cid = ip_base + vm_id

    return VMConfig(
        vm_id=vm_id,
        vm_type=vm_type,
        name=f"{name_prefix}-node-{vm_id}",
        mac_address=mac,
        ip_address=ip_addr,
        guest_cid=cid,
        disk_path=disk_path,
        bios_path=bios_path,
    )


def build_qemu_command(vm_config: VMConfig, tdx_enabled: bool = True) -> str:
    """Build QEMU command line for bridge-networked TDX VM"""

    # Base machine config with optional TDX
    if tdx_enabled:
        machine = "q35,accel=kvm,kernel-irqchip=split,confidential-guest-support=tdx,hpet=off"
        tdx_object = '-object \'{"qom-type":"tdx-guest","id":"tdx","quote-generation-socket":{"type":"vsock","cid":"2","port":"4050"}}\''
    else:
        machine = "q35,accel=kvm"
        tdx_object = ""

    # Build command parts
    parts = [
        "qemu-system-x86_64",
        f"-name {vm_config.qemu_name}",
        f"-machine {machine}",
        "-cpu host",
        f"-smp {vm_config.cpus}",
        f"-m {vm_config.memory_mb}M",
    ]

    if tdx_object:
        parts.append(tdx_object)

    parts.extend(
        [
            f"-bios {vm_config.bios_path}",
            f"-drive file={vm_config.disk_path},format=raw,if=virtio",
            f"-netdev bridge,id=net0,br={BRIDGE_NAME}",
            f"-device virtio-net-pci,netdev=net0,mac={vm_config.mac_address}",
            f"-device vhost-vsock-pci,guest-cid={vm_config.guest_cid}",
            "-display none",
            f"-serial file:{vm_config.console_log}",
            "-daemonize",
        ]
    )

    return " \\\n  ".join(parts)


def is_vm_running(config, vm_config: VMConfig) -> bool:
    """Check if VM process is running on remote host"""
    from .utils import remote_execute

    try:
        result = remote_execute(config, f"pgrep -f '{vm_config.qemu_name}'")
        return result.returncode == 0
    except Exception:
        return False


def launch_vm(config, vm_config: VMConfig, tdx_enabled: bool = True) -> tuple[bool, str]:
    """Launch a VM on the remote host"""
    from .utils import remote_execute

    # Check if already running
    if is_vm_running(config, vm_config):
        return True, f"VM {vm_config.name} already running"

    # Prepare disk (copy from Nix store, make writable)
    disk_dir = f"/tmp/guardian-vms/{vm_config.qemu_name}"
    disk_file = f"{disk_dir}/boot.img"

    setup_cmd = f"""
mkdir -p {disk_dir} &&
rm -f {disk_file} &&
cp {vm_config.disk_path} {disk_file} &&
chmod +rw {disk_file}
"""

    result = remote_execute(config, setup_cmd.strip())
    if result.returncode != 0:
        return False, f"Disk setup failed: {result.stderr}"

    # Build and launch QEMU command
    vm_config_copy = VMConfig(
        vm_id=vm_config.vm_id,
        vm_type=vm_config.vm_type,
        name=vm_config.name,
        mac_address=vm_config.mac_address,
        ip_address=vm_config.ip_address,
        guest_cid=vm_config.guest_cid,
        memory_mb=vm_config.memory_mb,
        cpus=vm_config.cpus,
        disk_path=disk_file,  # Use writable copy
        bios_path=vm_config.bios_path,
    )

    qemu_cmd = build_qemu_command(vm_config_copy, tdx_enabled)

    result = remote_execute(config, qemu_cmd)
    if result.returncode != 0:
        error_msg = result.stderr or result.stdout or "Unknown error"
        return False, f"QEMU launch failed: {error_msg}"

    return True, f"VM {vm_config.name} launched at {vm_config.ip_address}"


def kill_vm(config, vm_config: VMConfig) -> tuple[bool, str]:
    """Kill a specific VM on remote host"""
    from .utils import remote_execute

    kill_cmd = f"pkill -f '{vm_config.qemu_name}'"
    result = remote_execute(config, kill_cmd)

    # pkill returns 0 if processes killed, 1 if no processes found
    if result.returncode in [0, 1]:
        return True, f"VM {vm_config.name} stopped"
    else:
        return False, f"Failed to stop VM: {result.stderr}"


def kill_all_vms(config, vm_type: Optional[str] = None) -> tuple[bool, str]:
    """Kill all Guardian VMs or filter by type (dev/test)"""
    from .utils import remote_execute

    if vm_type:
        pattern = f"guardian-{vm_type}-vm-"
    else:
        pattern = "guardian-.*-vm-"

    kill_cmd = f"pkill -f '{pattern}' || true"
    result = remote_execute(config, kill_cmd)

    cleanup_cmd = "rm -rf /tmp/guardian-vms"
    remote_execute(config, cleanup_cmd)

    return True, f"All {vm_type or 'guardian'} VMs stopped"


def list_running_vms(config) -> List[str]:
    """List all running Guardian VMs"""
    from .utils import remote_execute

    try:
        result = remote_execute(config, "pgrep -fa 'guardian-.*-vm-' || true")
        if result.returncode == 0 and result.stdout:
            return [line.strip() for line in result.stdout.strip().split("\n") if line.strip()]
        return []
    except Exception:
        return []


def wait_for_ssh(config, vm_ip: str, timeout: int = 60, port: int = 22) -> bool:
    """Wait for SSH to be available on VM (via remote host)"""
    from .utils import remote_execute

    for i in range(timeout // 2):
        try:
            # Check SSH from remote host
            check_cmd = (
                f"timeout 2 ssh -o StrictHostKeyChecking=no -o ConnectTimeout=2 root@{vm_ip} 'echo ready' 2>/dev/null"
            )
            result = remote_execute(config, check_cmd, timeout=5)

            if result.returncode == 0 and "ready" in result.stdout:
                return True
        except Exception:
            pass

        time.sleep(2)

    return False


def setup_ssh_tunnel(config, vm_configs: List[VMConfig], base_port: int = 10000) -> List[tuple[int, str, int]]:
    """
    Setup SSH tunnels from local machine to VMs via remote host.
    Returns list of (local_port, vm_ip, vm_ssh_port) tuples.

    This creates tunnels like:
      localhost:10001 -> (via remote) -> 192.168.122.20:22
      localhost:10002 -> (via remote) -> 192.168.122.21:22

    Usage from tests:
      ssh -p 10001 root@localhost  # connects to test VM 1
    """
    tunnels = []

    for idx, vm_config in enumerate(vm_configs):
        local_port = base_port + idx + 1
        tunnels.append((local_port, vm_config.ip_address, 22))

    return tunnels
