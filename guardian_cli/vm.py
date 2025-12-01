"""Minimal TDX setup using Canonical's official method"""

import click
import json
from .utils import remote_execute, load_config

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


def wait_for_vm_ready(display, config, timeout=60):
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
            display.add_output(f"⏳ Waiting... ({i * 2}s)")
        time.sleep(2)

    raise Exception("VM failed to become ready")


@click.group()
def vm():
    """VM management using QEMU native tools"""
    pass


def launch_tdx_vm(config):
    """Launch NixOS guest VM"""
    try:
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

        return True, "Guest VM launched"

    except Exception as e:
        return False, f"Launch error: {str(e)}"
