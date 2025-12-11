import click
import json
import time
import subprocess
from typing import Optional
from .utils import remote_execute, load_config
from rich.progress import Progress


BRIDGE_NAME = "br0"
DEV_VM_IP = "192.168.122.10"
TEST_VM_BASE_IP = "192.168.122.20"


def build_qemu_command(name: str, ip: str, mac: str, cid: int, disk: str, bios: str, tdx: bool = True) -> str:
    """Build QEMU command for bridge-networked VM."""
    if tdx:
        machine = "q35,accel=kvm,kernel-irqchip=split,confidential-guest-support=tdx,hpet=off"
        tdx_obj = '-object \'{"qom-type":"tdx-guest","id":"tdx","quote-generation-socket":{"type":"vsock","cid":"2","port":"4050"}}\''
    else:
        machine = "q35,accel=kvm"
        tdx_obj = ""

    parts = [
        "qemu-system-x86_64",
        f"-name {name}",
        f"-machine {machine}",
        "-cpu host",
        "-smp 8",
        "-m 16G",
    ]

    if tdx_obj:
        parts.append(tdx_obj)

    parts.extend(
        [
            f"-bios {bios}",
            f"-drive file={disk},format=raw,if=virtio",
            f"-netdev bridge,id=net0,br={BRIDGE_NAME}",
            f"-device virtio-net-pci,netdev=net0,mac={mac}",
            f"-device vhost-vsock-pci,guest-cid={cid}",
            "-display none",
            f"-serial file:/tmp/{name}-console.log",
            "-daemonize",
        ]
    )

    return " \\\n  ".join(parts)


def check_vm_status(config, target_ip: Optional[str] = None, name: Optional[str] = None) -> str:
    """
    Check VM status. Returns 'running', 'starting', or 'stopped'.

    Args:
        config: Guardian config
        target_ip: IP to check SSH connectivity (optional)
        name: VM process name to check (optional)
    """
    from .utils import remote_execute

    # Check if process is running by name
    if name is not None:
        try:
            remote_execute(config, f"pgrep -f '{name}'", streaming=False, raise_on_nonzero=True)
            # If no exception, process is running
        except:
            return "stopped"

    # Check SSH connectivity if target_ip provided
    if target_ip is not None:
        # Fast TCP port check using netcat (bypasses SSH handshake overhead)
        check_cmd = f"nc -z -w1 {target_ip} 22 >/dev/null 2>&1 && echo 'open'"
        try:
            result = remote_execute(config, check_cmd, timeout=3, streaming=False)
            if "open" in result.stdout:  # type: ignore
                return "running"
        except:
            pass
        return "starting"

    return "running" if name is not None else "stopped"


def wait_for_vm_ready(config, target_ip: str, timeout: int = 60):
    """Wait for VM to reach 'running' state."""
    for i in range(timeout // 2):
        status = check_vm_status(config, target_ip=target_ip)
        if status == "running":
            return

        if i % 5 == 0:
            print(f"Waiting for VM... ({i * 2}s)")
        time.sleep(2)

    raise Exception(f"VM at {target_ip} failed to become ready")


def kill_all_vms(config):
    """Kill all Guardian VMs."""
    from .utils import remote_execute

    remote_execute(config, "pkill -f 'guardian-' || true", streaming=False)
    remote_execute(config, "rm -rf /tmp/guardian-vms", streaming=False)


def setup_trust_authority_config(config):
    """Setup Intel Trust Authority config in guest VM."""
    ta_config = config.get("trustauthority", {})
    if not ta_config or not ta_config.get("api_key"):
        print("No Trust Authority config")
        return

    api_key = ta_config["api_key"]
    region = ta_config.get("region", "us")

    region_urls = {
        "us": {
            "trustauthority_url": "https://portal.trustauthority.intel.com",
            "trustauthority_api_url": "https://api.trustauthority.intel.com",
        },
        "eu": {
            "trustauthority_url": "https://portal.eu.trustauthority.intel.com",
            "trustauthority_api_url": "https://api.eu.trustauthority.intel.com",
        },
    }

    if region not in region_urls:
        print(f"Invalid region: {region}")
        return

    print(f"Setting up Trust Authority ({region})...")

    config_data = {**region_urls[region], "trustauthority_api_key": api_key}
    config_json = json.dumps(config_data, indent=2)

    try:
        remote_execute(config, "mkdir -p /etc/trustauthority", streaming=False, target="192.168.122.10", timeout=10)

        write_cmd = f"cat > /etc/trustauthority/config.json << 'EOF'\n{config_json}\nEOF"
        remote_execute(config, write_cmd, streaming=False, target="192.168.122.10", timeout=10)

        remote_execute(
            config, "chmod 600 /etc/trustauthority/config.json", streaming=False, target="192.168.122.10", timeout=10
        )
        remote_execute(
            config,
            "chown root:root /etc/trustauthority/config.json",
            streaming=False,
            target="192.168.122.10",
            timeout=10,
        )

        print("Trust Authority configured")
    except Exception as e:
        print(f"Trust Authority setup failed: {e}")


def build_vm_image(
    config,
    local_path: str,
    remote_path: str = "~/nixos-tdx",
    build_cmd: str = "nix build -f guest-vm.nix -L -o guest-vm-result",
    rsync_excludes: Optional[list] = None,
    rsync_includes: Optional[list] = None,
    progress: Optional[Progress] = None,
):
    """
    Build a VM image with configurable source sync and build command.

    Args:
        config: Guardian config
        local_path: Local directory to sync (default: auto-detect git root)
        remote_path: Remote destination path
        build_cmd: Build command to execute in remote_path
        rsync_excludes: List of patterns to exclude from rsync
        progress: Optional Rich Progress object for detailed progress tracking

    Raises:
        Exception: If sync or build fails
    """

    if rsync_excludes is None:
        rsync_excludes = ["logs/", "*.qcow2", "result", "*-result"]

    # Progress tracking
    sync_task = None
    build_task = None

    if progress:
        sync_task = progress.add_task("Syncing files to remote", total=100)

    print(f"Syncing {local_path} to {remote_path}...")

    # Build rsync exclude args
    exclude_args = " ".join([f"--exclude='{pattern}'" for pattern in rsync_excludes])
    include_args = " ".join([f"--include='{pattern}'" for pattern in rsync_includes]) if rsync_includes else ""

    # Use shared SSH configuration
    from .utils import _build_rsync_ssh_opts

    ssh_opts = _build_rsync_ssh_opts(config)

    remote_config = config["remote"]
    rsync_cmd = f"""
    rsync -azv --delete {exclude_args} {include_args} \
      -e "ssh {ssh_opts}" \
      {local_path}/ {remote_config["username"]}@{remote_config["host"]}:{remote_path}/
    """

    result = subprocess.run(rsync_cmd, shell=True, text=True)
    if result.returncode != 0:
        raise Exception("Failed to sync files to remote")

    if progress and sync_task is not None:
        progress.update(sync_task, completed=100)

    print("✅ Sync complete\n")

    # Build phase
    if progress:
        build_task = progress.add_task("Building VM image", total=100)
        progress.update(build_task, completed=10)

    print("Building VM image (this may take several minutes)...")

    remote_execute(config, f"cd {remote_path} && {build_cmd}", streaming=True, raise_on_nonzero=True)

    if progress and build_task is not None:
        progress.update(build_task, completed=100)

    print("\n✅ VM image built successfully\n")


def launch_vm(
    config: dict,
    name: str,
    mac: str,
    ip: str,
    cid: int,
    bios_path: str,
    disk_path: str,
    cleanup_existing: bool = True,
    progress: Optional[Progress] = None,
):
    """Launch a VM with a given name, MAC address, CID, BIOS path, and disk image path."""

    vm_status = check_vm_status(config, target_ip=ip)

    if vm_status == "running" and cleanup_existing:
        print(f"VM already running at {ip}... Killing existing VM")
        remote_execute(config, f"pkill -f 'qemu.*{mac}' || true", streaming=False)

        while True:
            qemu_pid = remote_execute(config, f"pgrep -f 'qemu.*{mac}' || true", streaming=False)
            if qemu_pid.stdout.strip() == "":  # type: ignore
                print("Existing VM killed")
                break
            time.sleep(1)

    elif vm_status == "running" and not cleanup_existing:
        print(f"VM already running at {ip}...")
        return

    # Copy boot image to writable location (Nix store paths are read-only)
    writable_boot_path = f"/tmp/guardian-{name}.img"
    remote_execute(config, f"rm -f {writable_boot_path}", streaming=False)

    print("Copying boot image to writable location...")
    remote_execute(
        config,
        f"cp {disk_path} {writable_boot_path} && chmod 644 {writable_boot_path}",
        streaming=False,
        raise_on_nonzero=True,
    )

    qemu_cmd = build_qemu_command(name, ip, mac, cid, writable_boot_path, bios_path, tdx=True)

    launch_vm_task = None
    if progress:
        launch_vm_task = progress.add_task(f"Launching VM ({name})", total=None)
        progress.update(launch_vm_task, completed=1)

    remote_execute(config, qemu_cmd, streaming=False, raise_on_nonzero=True)

    vm_status = check_vm_status(config, target_ip=ip)
    if vm_status == "running":
        print(f"VM launched at {ip}")

    if progress and launch_vm_task is not None:
        progress.update(launch_vm_task, completed=100)
