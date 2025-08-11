"""Minimal VM management using QEMU native tools"""

import click
import json
from .utils import remote_execute, load_config

QMP_SOCKET = "/tmp/guardian-qmp.sock"
SSH_PORT = 2222


def qmp_cmd(config, command, **args):
    """Send QMP command via socat"""
    cmd_json = json.dumps({"execute": command, "arguments": args})
    result = remote_execute(config, f"echo '{cmd_json}' | socat - unix-connect:{QMP_SOCKET} 2>/dev/null")
    try:
        return json.loads(result.stdout)
    except:
        return None


def is_running(config):
    """Check if VM is running via QMP or process"""
    status = qmp_cmd(config, "query-status")
    if status and status.get("return", {}).get("status") == "running":
        return True
    # Fallback to process check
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
    """Show VM status via QMP"""
    config = load_config()

    if not is_running(config):
        click.echo("⚫ VM Status: Stopped")
        return

    click.echo("🟢 VM Status: Running")

    # Get VM info via QMP
    if version := qmp_cmd(config, "query-version"):
        qemu = version.get("return", {}).get("qemu", {})
        click.echo(f"📋 QEMU: {qemu.get('major', 0)}.{qemu.get('minor', 0)}.{qemu.get('micro', 0)}")

    if cpus := qmp_cmd(config, "query-cpus-fast"):
        click.echo(f"🖥️  CPUs: {len(cpus.get('return', []))}")

    # Test SSH
    result = remote_execute(
        config,
        f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo connected" 2>/dev/null',
    )
    ssh_status = "✅ Connected" if "connected" in result.stdout else "❌ Not responding"
    click.echo(f"🔑 SSH: {ssh_status}")


@vm.command()
def monitor():
    """Connect to QEMU monitor (QMP)"""
    config = load_config()
    click.echo(f"🔧 Connecting to QMP: {QMP_SOCKET}")
    click.echo('💡 Try: {"execute": "query-status"}')
    try:
        remote_execute(config, f"socat - unix-connect:{QMP_SOCKET}", interactive=True)
    except KeyboardInterrupt:
        click.echo("\n👋 Monitor session ended")


@vm.command()
@click.option("--follow", "-f", is_flag=True, help="Follow log output")
def logs(follow):
    """Show QEMU logs"""
    config = load_config()
    workspace = config["paths"]["workspace"]
    log_file = f"{workspace}/test-vm-instance/vm.log"

    if follow:
        cmd = f"tail -f {log_file} 2>/dev/null || echo 'No logs found'"
        try:
            for line in remote_execute(config, cmd, streaming=True):
                if line is not None:
                    click.echo(line)
        except KeyboardInterrupt:
            click.echo("\n📝 Log following stopped")
    else:
        result = remote_execute(config, f"cat {log_file} 2>/dev/null || echo 'No logs found'")
        click.echo(result.stdout)


@vm.command()
@click.argument("vm_name", required=False, default="guardian-tdx-vm")
def kill(vm_name):
    """Kill QEMU VM (defaults to guardian-tdx-vm)"""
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

    click.echo("🧹 Cleaning up VM resources...")
    remote_execute(config, "pkill -f qemu-system-x86_64 2>/dev/null || true")
    remote_execute(config, f"rm -rf {workspace}/test-vm-instance/ {workspace}/test-vm {QMP_SOCKET}")
    click.echo("✅ Cleanup complete")


@vm.command()
def diagnose():
    """Comprehensive TDX infrastructure diagnostics"""
    config = load_config()
    workspace = config["paths"]["workspace"]
    
    click.echo("🔍 TDX Infrastructure Diagnostics")
    
    # Hardware
    click.echo("\n🖥️  Hardware:")
    result = remote_execute(config, "lscpu | grep 'Model name' | cut -d: -f2")
    click.echo(f"   CPU: {result.stdout.strip()}")
    result = remote_execute(config, "grep -o tdx /proc/cpuinfo | head -1")
    click.echo(f"   {'✅' if 'tdx' in result.stdout else '❌'} TDX CPU features")
    result = remote_execute(config, "[ -c /dev/cpu/0/msr ] && rdmsr 0x982 2>/dev/null | grep -q . && echo enabled || echo disabled")
    click.echo(f"   {'✅' if 'enabled' in result.stdout else '❌'} TDX MSR: {result.stdout.strip()}")
    
    # Kernel
    click.echo("\n🐧 Kernel:")
    result = remote_execute(config, "uname -r")
    click.echo(f"   Version: {result.stdout.strip()}")
    result = remote_execute(config, "lsmod | grep -E '(kvm|tdx)' | wc -l")
    click.echo(f"   {'✅' if int(result.stdout.strip()) > 0 else '❌'} KVM/TDX modules: {result.stdout.strip()} loaded")
    result = remote_execute(config, "[ -c /dev/kvm ] && echo yes || echo no")
    click.echo(f"   {'✅' if 'yes' in result.stdout else '❌'} /dev/kvm available")
    
    # QEMU
    click.echo("\n🔧 QEMU:")
    result = remote_execute(config, "qemu-system-x86_64 --version | head -1")
    click.echo(f"   Version: {result.stdout.strip()}")
    result = remote_execute(config, "qemu-system-x86_64 -machine help | grep -i tdx | wc -l")
    click.echo(f"   {'✅' if int(result.stdout.strip()) > 0 else '❌'} TDX machine types: {result.stdout.strip()}")
    
    # TDVF Firmware
    click.echo("\n🔒 TDVF Firmware:")
    tdvf_paths = [f"{workspace}/TDVF.fd", "/usr/share/qemu/TDVF.fd", "/usr/share/edk2/ovmf/TDVF.fd"]
    tdvf_found = False
    for path in tdvf_paths:
        result = remote_execute(config, f"[ -f {path} ] && stat -c %s {path} || echo missing")
        if "missing" not in result.stdout:
            size_mb = int(result.stdout.strip()) / (1024 * 1024)
            click.echo(f"   ✅ Found: {path} ({size_mb:.1f} MB)")
            tdvf_found = True
            break
    if not tdvf_found:
        click.echo("   ❌ TDVF not found - run 'guardian setup-host'")
    
    # VM Resources
    click.echo("\n📁 VM Resources:")
    vm_files = ["vmlinux", "rootfs.img", "code.ext4", "cargo-toolchain.ext4", "test-binaries.ext4"]
    for file in vm_files:
        result = remote_execute(config, f"[ -f {workspace}/test-vm-instance/{file} ] && stat -c %s {workspace}/test-vm-instance/{file} || echo missing")
        if "missing" in result.stdout:
            click.echo(f"   ❌ {file}: missing")
        else:
            size_mb = int(result.stdout.strip()) / (1024 * 1024)
            click.echo(f"   ✅ {file}: {size_mb:.1f} MB")
    
    # Current VM
    click.echo("\n🚀 Current VM:")
    running = is_running(config)
    click.echo(f"   {'✅' if running else '❌'} QEMU: {'Running' if running else 'Stopped'}")
    if running:
        result = remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo OK" 2>/dev/null')
        click.echo(f"   {'✅' if 'OK' in result.stdout else '❌'} SSH: {'Connected' if 'OK' in result.stdout else 'Failed'}")
        if 'OK' in result.stdout:
            result = remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "[ -c /dev/tdx_guest ] && echo yes || echo no" 2>/dev/null')
            click.echo(f"   {'✅' if 'yes' in result.stdout else '❌'} TDX Guest: {'Active' if 'yes' in result.stdout else 'Inactive'}")
    
    click.echo("\n💡 Run 'guardian setup-host' to fix infrastructure issues")


# Keep existing functions for compatibility
def is_vm_running_and_ready():
    """Check if QEMU VM is running and SSH ready"""
    config = load_config()
    return (
        is_running(config)
        and "ready"
        in remote_execute(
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
