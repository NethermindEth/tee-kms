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
    result = remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo connected" 2>/dev/null')
    ssh_status = "✅ Connected" if "connected" in result.stdout else "❌ Not responding"
    click.echo(f"🔑 SSH: {ssh_status}")

@vm.command()
def monitor():
    """Connect to QEMU monitor (QMP)"""
    config = load_config()
    click.echo(f"🔧 Connecting to QMP: {QMP_SOCKET}")
    click.echo("💡 Try: {\"execute\": \"query-status\"}")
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
def kill():
    """Kill QEMU VM"""
    config = load_config()
    result = remote_execute(config, "pkill -f qemu-system-x86_64 2>/dev/null")
    remote_execute(config, f"rm -f {QMP_SOCKET}")
    click.echo("✅ QEMU VM killed" if result.returncode == 0 else "⚫ No QEMU VM running")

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
    """Simple QEMU diagnostics"""
    config = load_config()
    click.echo("🔍 QEMU Diagnostics")
    
    # QEMU running
    running = is_running(config)
    click.echo(f"{'✅' if running else '❌'} QEMU: {'Running' if running else 'Not running'}")
    
    # SSH test
    if running:
        result = remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo OK" 2>/dev/null')
        click.echo(f"{'✅' if 'OK' in result.stdout else '❌'} SSH: {'Responding' if 'OK' in result.stdout else 'Not responding'}")
    
    # TDX support
    result = remote_execute(config, "grep -q tdx /proc/cpuinfo && echo 'yes' || echo 'no'")
    click.echo(f"{'✅' if 'yes' in result.stdout else '❌'} TDX: {'Available' if 'yes' in result.stdout else 'Not available'}")

# Keep existing functions for compatibility
def is_vm_running_and_ready():
    """Check if QEMU VM is running and SSH ready"""
    config = load_config()
    return is_running(config) and "ready" in remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo ready" 2>/dev/null').stdout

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
