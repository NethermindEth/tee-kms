"""VM management with bridge networking support"""

import click
import json
from .utils import remote_execute, load_config
from .qemu_bridge import (
    allocate_vm_config,
    launch_vm,
    kill_vm,
    kill_all_vms,
    list_running_vms,
    is_vm_running,
    wait_for_ssh,
)

# Legacy constants (kept for backward compatibility)
QMP_SOCKET = "/tmp/guardian-qmp.sock"
SSH_PORT = 2222
QEMU_LOG_FILE = "/tmp/guardian-qemu.log"
VM_CONSOLE_LOG = "/tmp/guardian-console.log"


def is_vm_running_and_ready(config):
    """Check if guest VM SSH is ready (via ProxyJump with multiplexing)"""
    from .utils import guest_execute

    try:
        result = guest_execute(config, "echo ready", streaming=False, timeout=10)
        return result.returncode == 0 and "ready" in result.stdout  # type: ignore[union-attr]
    except Exception:
        return False


def wait_for_vm_ready(config, timeout=60):
    """Wait for guest VM SSH to be ready"""
    import time
    from .utils import guest_execute

    for i in range(timeout // 2):
        try:
            result = guest_execute(config, "echo ready", streaming=False, timeout=10)  # type: ignore[misc]
            if result.returncode == 0 and "ready" in result.stdout:  # type: ignore[misc]
                return
        except Exception:
            pass

        if i % 5 == 0:
            print(f"Waiting... ({i * 2}s)")
        time.sleep(2)

    raise Exception("VM failed to become ready")


def setup_trust_authority_config(config):
    """Setup Trust Authority config in guest VM after first launch"""
    from .utils import guest_execute

    ta_config = config.get("trustauthority", {})
    if not ta_config or not ta_config.get("api_key"):
        print("No Trust Authority config - skipping")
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
        print(f"Invalid region '{region}' - skipping")
        return

    print(f"Setting up Trust Authority ({region})...")

    config_data = {**region_urls[region], "trustauthority_api_key": api_key}
    config_json = json.dumps(config_data, indent=2)

    try:
        guest_execute(config, "mkdir -p /etc/trustauthority", streaming=False, timeout=10)

        write_cmd = f"cat > /etc/trustauthority/config.json << 'TRUSTAUTHORITY_EOF'\n{config_json}\nTRUSTAUTHORITY_EOF"
        guest_execute(config, write_cmd, streaming=False, timeout=10)

        guest_execute(config, "chmod 600 /etc/trustauthority/config.json", streaming=False, timeout=10)
        guest_execute(config, "chown root:root /etc/trustauthority/config.json", streaming=False, timeout=10)

        print("✅ Trust Authority configured")

    except Exception as e:
        print(f"Trust Authority setup failed: {e}")


@click.group()
def vm():
    """VM management using QEMU native tools"""
    pass


@vm.command()
@click.option("--vm-id", default=0, help="VM ID (default: 0)")
@click.option("--legacy", is_flag=True, help="Use legacy user networking instead of bridge")
def launch(vm_id, legacy):
    """Launch the interactive development VM"""
    config = load_config()

    use_bridge = not legacy
    success, msg = launch_tdx_vm(config, vm_id=vm_id, use_bridge=use_bridge)

    if success:
        click.echo(f"✅ {msg}")
    else:
        click.echo(f"❌ {msg}")
        raise SystemExit(1)


@vm.command()
def status():
    """Show status of all running VMs"""
    config = load_config()

    vms = list_running_vms(config)
    if vms:
        click.echo("🟢 Running VMs:")
        for vm in vms:
            click.echo(f"  {vm}")
    else:
        click.echo("⚪ No VMs running")


@vm.command()
@click.option("--vm-type", type=click.Choice(["dev", "test", "all"]), default="all", help="VM type to kill")
def kill(vm_type):
    """Kill Guardian VMs"""
    config = load_config()

    if vm_type == "all":
        vm_type = None

    success, msg = kill_all_vms(config, vm_type)
    if success:
        click.echo(f"✅ {msg}")
    else:
        click.echo(f"❌ {msg}")
        raise SystemExit(1)


def launch_tdx_vm(config, vm_id: int = 0, use_bridge: bool = True):
    """
    Launch NixOS guest VM (interactive development environment)

    Args:
        config: Guardian config
        vm_id: VM ID (default 0 for single dev VM)
        use_bridge: Use bridge networking (default True)
    """
    try:
        # Determine disk and BIOS paths
        disk_path = "~/nixos-tdx/guest-vm-result/boot.img"
        bios_path = "~/nixos-tdx/guest-vm-result/OVMF_DEBUG.fd"

        # Allocate VM config
        vm_config = allocate_vm_config(
            vm_id=vm_id,
            vm_type="dev",
            disk_path=disk_path,
            bios_path=bios_path,
        )

        if use_bridge:
            # Launch with bridge networking
            success, msg = launch_vm(config, vm_config, tdx_enabled=True)
            if success:
                return True, f"{msg} (bridge: {vm_config.ip_address})"
            return False, msg
        else:
            # Legacy user networking (for backward compatibility)
            check = remote_execute(config, "pgrep -f 'guardian-tdx-vm'")
            if check.returncode == 0:
                return True, "VM already running"

            setup_cmd = "cd ~/nixos-tdx && rm -f boot.img && cp guest-vm-result/boot.img . && chmod +rw boot.img"
            remote_execute(config, setup_cmd)

            qemu_cmd = f"""
cd ~/nixos-tdx &&
qemu-system-x86_64 \\
  -name guardian-tdx-vm \\
  -machine q35,accel=kvm,kernel-irqchip=split,confidential-guest-support=tdx,hpet=off \\
  -cpu host \\
  -smp 8 \\
  -m 16G \\
  -object '{{"qom-type":"tdx-guest","id":"tdx","quote-generation-socket":{{"type":"vsock","cid":"2","port":"4050"}}}}' \\
  -bios guest-vm-result/OVMF_DEBUG.fd \\
  -drive file=boot.img,format=raw,if=virtio \\
  -netdev user,id=net0,hostfwd=tcp::{SSH_PORT}-:22 \\
  -device virtio-net-pci,netdev=net0 \\
  -device vhost-vsock-pci,guest-cid=3 \\
  -display none \\
  -serial file:{VM_CONSOLE_LOG} \\
  -daemonize
"""

            launch_result = remote_execute(config, qemu_cmd.strip())

            if launch_result.returncode != 0:
                error_msg = launch_result.stderr or launch_result.stdout or "Unknown error"
                return False, f"QEMU launch failed: {error_msg}"

            return True, "Guest VM launched (user network)"

    except Exception as e:
        return False, f"Launch error: {str(e)}"
