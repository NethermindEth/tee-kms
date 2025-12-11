import click
import json
import time
from .utils import remote_execute, load_config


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


def is_vm_running(config, name: str) -> bool:
    """Check if VM process is running."""
    result = remote_execute(config, f"pgrep -f '{name}'", streaming=False)
    return result.returncode == 0  # type: ignore


def launch_vm(config, name: str, ip: str, mac: str, cid: int, disk_path: str, bios_path: str, tdx: bool = True):
    """Launch a VM on remote host."""
    if is_vm_running(config, name):
        return

    vm_dir = f"/tmp/guardian-vms/{name}"
    disk_file = f"{vm_dir}/boot.img"

    setup_cmd = f"mkdir -p {vm_dir} && rm -f {disk_file} && cp {disk_path} {disk_file} && chmod +rw {disk_file}"
    result = remote_execute(config, setup_cmd, streaming=False)
    if result.returncode != 0:  # type: ignore
        raise Exception(f"Disk setup failed: {result.stderr}")  # type: ignore

    qemu_cmd = build_qemu_command(name, ip, mac, cid, disk_file, bios_path, tdx)
    result = remote_execute(config, qemu_cmd, streaming=False)
    if result.returncode != 0:  # type: ignore
        raise Exception(f"QEMU launch failed: {result.stderr or result.stdout}")  # type: ignore


def kill_all_vms(config):
    """Kill all Guardian VMs."""
    remote_execute(config, "pkill -f 'guardian-' || true", streaming=False)
    remote_execute(config, "rm -rf /tmp/guardian-vms", streaming=False)


def list_running_vms(config):
    """List running Guardian VMs."""
    result = remote_execute(config, "pgrep -fa 'guardian-' || true", streaming=False)
    if result.returncode == 0 and result.stdout:  # type: ignore
        return [line.strip() for line in result.stdout.strip().split("\n") if line.strip()]  # type: ignore
    return []


def wait_for_ssh(config, target_ip: str, timeout: int = 60) -> bool:
    """Wait for SSH to be available on VM."""
    for _ in range(timeout // 2):
        try:
            check_cmd = f"timeout 2 ssh -o StrictHostKeyChecking=no -o ConnectTimeout=2 root@{target_ip} 'echo ready' 2>/dev/null"
            result = remote_execute(config, check_cmd, timeout=5, streaming=False)
            if result.returncode == 0 and "ready" in result.stdout:  # type: ignore
                return True
        except:
            pass
        time.sleep(2)
    return False


def is_vm_running_and_ready(config) -> bool:
    """Check if dev VM is running and SSH ready via bridge network."""
    result = remote_execute(config, "cd /workspace && echo ready", streaming=False, target="192.168.122.10")
    return result.returncode == 0 and "ready" in result.stdout  # type: ignore


def wait_for_vm_ready(config, timeout=60):
    """Wait for dev VM SSH to be ready via bridge network."""
    for i in range(timeout // 2):
        try:
            result = remote_execute(config, "echo ready", streaming=False, target="192.168.122.10", timeout=10)
            if result.returncode == 0 and "ready" in result.stdout:  # type: ignore
                return
        except:
            pass

        if i % 5 == 0:
            print(f"Waiting... ({i * 2}s)")
        time.sleep(2)

    raise Exception("VM failed to become ready")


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


def launch_dev_vm(config) -> bool:
    """Launch the single development VM."""
    disk_path = "~/nixos-tdx/guest-vm-result/boot.img"
    bios_path = "~/nixos-tdx/guest-vm-result/OVMF_DEBUG.fd"

    name = "guardian-dev-vm-0"
    ip = DEV_VM_IP
    mac = "52:54:00:12:34:0a"
    cid = 10

    if is_vm_running(config, name):
        return False

    launch_vm(config, name, ip, mac, cid, disk_path, bios_path, tdx=True)
    return True


@click.group()
def vm():
    pass


@vm.command()
def launch():
    """Launch the dev VM"""
    config = load_config()

    was_launched = launch_dev_vm(config)
    if was_launched:
        print(f"Dev VM launched at {DEV_VM_IP}")
    else:
        print("Dev VM already running")


@vm.command()
def status():
    """Show VM status"""
    config = load_config()

    vms = list_running_vms(config)
    if vms:
        print("Running VMs:")
        for vm in vms:
            print(f"  {vm}")
    else:
        print("No VMs running")


@vm.command()
def kill():
    """Kill all VMs"""
    config = load_config()
    kill_all_vms(config)
    print("All VMs stopped")
