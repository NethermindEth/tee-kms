"""Minimal TDX setup using Canonical's official method"""

import click
import json
from .utils import remote_execute, load_config, TeeLogger
from .textual_display import launch_tui

QMP_SOCKET = "/tmp/guardian-qmp.sock"
SSH_PORT = 2222


def setup_host():
    """Setup TDX host using Canonical's official method"""
    config = load_config()
    logger = TeeLogger("logs/guardian_setup_host.log")

    try:
        display = launch_tui(logger, "Guardian TDX Host Setup")
        with display.live_display() as execute_work:

            def work_func(display):
                # Clone Canonical TDX repository
                display.set_current_step("clone", "Cloning Canonical TDX repository")
                for line in remote_execute(config, """
                    cd /tmp && rm -rf tdx &&
                    git clone https://github.com/canonical/tdx.git
                """.strip(), streaming=True):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)

                # Run Canonical setup script
                display.set_current_step("install", "Installing TDX stack")
                for line in remote_execute(config, """
                    cd /tmp/tdx && sudo ./setup-tdx-host.sh
                """.strip(), streaming=True):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)

                display.clear_current_step()
                display.add_output("✅ TDX host setup complete!")
                display.add_output("🔄 Reboot required: sudo reboot")

            execute_work(work_func)
    finally:
        logger.close()


def qmp_cmd(config, command, **args):
    """Send QMP command"""
    cmd_json = json.dumps({"execute": command, "arguments": args})
    result = remote_execute(config, f"echo '{cmd_json}' | socat - unix-connect:{QMP_SOCKET} 2>/dev/null")
    try:
        return json.loads(result.stdout)
    except:
        return None


def is_running(config):
    """Check if VM is running"""
    status = qmp_cmd(config, "query-status")
    if status and status.get("return", {}).get("status") == "running":
        return True
    result = remote_execute(config, "pgrep -f qemu-system-x86_64 >/dev/null")
    return result.returncode == 0


@click.group()
def vm():
    """VM management using QEMU native tools"""
    pass


@vm.command()
def list():
    """List VM instances"""
    config = load_config()
    if is_running(config):
        click.echo(f"🟢 guardian-tdx-vm - Running (SSH: localhost:{SSH_PORT})")
    else:
        click.echo("⚫ No VMs running")


@vm.command()
def status():
    """Show VM status"""
    config = load_config()
    if not is_running(config):
        click.echo("⚫ VM Status: Stopped")
        return

    click.echo("🟢 VM Status: Running")
    result = remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo connected" 2>/dev/null')
    ssh_status = "✅ Connected" if "connected" in result.stdout else "❌ Not responding"
    click.echo(f"🔑 SSH: {ssh_status}")


@vm.command()
@click.argument("vm_name", required=False, default="guardian-tdx-vm")
def kill(vm_name):
    """Kill QEMU VM"""
    config = load_config()
    qmp_result = qmp_cmd(config, "quit")
    if qmp_result:
        click.echo(f"✅ VM '{vm_name}' killed")
    else:
        click.echo(f"⚫ No VM '{vm_name}' running")


@vm.command()
def cleanup():
    """Clean up VM resources"""
    config = load_config()
    workspace = config["paths"]["workspace"]
    remote_execute(config, f"pkill -f qemu-system-x86_64 2>/dev/null || true")
    remote_execute(config, f"rm -rf {workspace}/test-vm-instance/ {workspace}/test-vm {QMP_SOCKET}")
    click.echo("✅ Cleanup complete")


@vm.command()
def diagnose():
    """TDX diagnostics"""
    config = load_config()
    
    click.echo("🔍 TDX Infrastructure Diagnostics")
    
    # TDX Kernel
    result = remote_execute(config, "dpkg -l | grep linux-intel | head -1 || echo 'Not installed'")
    kernel_status = "✅ Installed" if "linux-intel" in result.stdout else "❌ Not installed"
    click.echo(f"\n🐧 TDX Kernel: {kernel_status}")
    if "linux-intel" in result.stdout:
        version = result.stdout.split()[2] if len(result.stdout.split()) > 2 else "unknown"
        click.echo(f"   Version: {version}")
    
    # QEMU TDX Support
    result = remote_execute(config, "qemu-system-x86_64 -machine help | grep tdx | wc -l")
    tdx_machines = int(result.stdout.strip()) if result.stdout.strip().isdigit() else 0
    qemu_status = "✅ Available" if tdx_machines > 0 else "❌ Not available"
    click.echo(f"\n🔧 QEMU TDX: {qemu_status}")
    if tdx_machines > 0:
        click.echo(f"   TDX machine types: {tdx_machines}")
    
    # TDX Module Status
    result = remote_execute(config, "dmesg | grep 'tdx: TDX module initialized' || echo 'Not found'")
    module_status = "✅ Initialized" if "initialized" in result.stdout else "❌ Not initialized"
    click.echo(f"\n🔒 TDX Module: {module_status}")
    
    # TDVF Firmware
    workspace = config["paths"]["workspace"]
    tdvf_paths = [f"{workspace}/TDVF.fd", "/usr/share/qemu/TDVF.fd", "/usr/share/edk2/ovmf/TDVF.fd"]
    tdvf_found = False
    for path in tdvf_paths:
        result = remote_execute(config, f"[ -f {path} ] && echo 'found' || echo 'missing'")
        if "found" in result.stdout:
            click.echo(f"\n🔐 TDVF Firmware: ✅ Found at {path}")
            tdvf_found = True
            break
    if not tdvf_found:
        click.echo(f"\n🔐 TDVF Firmware: ❌ Not found")
    
    # Current VM
    running = is_running(config)
    click.echo(f"\n🚀 Current VM: {'✅ Running' if running else '❌ Stopped'}")
    if running:
        result = remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "[ -c /dev/tdx_guest ] && echo yes || echo no" 2>/dev/null')
        if 'yes' in result.stdout:
            click.echo("   TDX Guest: ✅ Active")
        elif 'no' in result.stdout:
            click.echo("   TDX Guest: ❌ Inactive")
    
    if kernel_status == "❌ Not installed" or qemu_status == "❌ Not available":
        click.echo("\n💡 Run 'guardian setup-host' to install TDX components")


# Compatibility functions
def is_vm_running_and_ready():
    """Check if QEMU VM is running and SSH ready"""
    config = load_config()
    return (
        is_running(config)
        and "ready" in remote_execute(
            config,
            f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo ready" 2>/dev/null',
        ).stdout
    )


def cleanup_vm_resources(display=None):
    """Cleanup QEMU VM resources"""
    config = load_config()
    workspace = config["paths"]["workspace"]
    cmd = f"pkill -f qemu-system-x86_64 2>/dev/null || true; rm -rf {workspace}/test-vm-instance/ {workspace}/test-vm {QMP_SOCKET}"

    if display:
        display.add_output("🧹 Cleaning up QEMU VM...")
        remote_execute(config, cmd)
        display.add_output("✅ Cleanup complete")
    else:
        remote_execute(config, cmd)
        click.echo("✅ Cleanup complete")
    return True
