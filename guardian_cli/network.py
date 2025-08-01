import click
from .utils import remote_execute, load_config

# QEMU user networking (no TAP required)
GUEST_IP = "10.0.2.15"  # QEMU default guest IP
HOST_SSH_PORT = 2222    # Host port forwarded to guest SSH


@click.group()
def network():
    """Network management commands"""
    pass


@network.command()
def setup():
    """Setup host networking for QEMU TDX VMs"""
    click.echo("🎉 QEMU user networking requires no host setup!")
    click.echo("✅ Network ready for QEMU VM launch")


@network.command()
def status():
    """Check network status"""
    click.echo("🎉 QEMU user networking is always ready")
    click.echo(f"✅ SSH will be available on localhost:{HOST_SSH_PORT}")


@network.command()
def show():
    """Show network configuration"""
    from .utils import format_table

    table_rows = [
        ["Network Type", "QEMU User Networking", "Built-in NAT networking"],
        ["Guest IP", GUEST_IP, "VM network address"],
        ["SSH Access", f"localhost:{HOST_SSH_PORT}", "Host SSH port forwarding"],
        ["Status", "✅ Always Ready", "No setup required"]
    ]

    headers = ["🌐 Network Configuration", "Value", "Description"]
    click.echo(format_table(table_rows, headers))


@network.command()
def cleanup():
    """Network configuration cleanup"""
    config = load_config()

    click.echo("🌐 Network cleanup...")

    cleanup_script = """
    echo "🔥 Killing QEMU processes..."
    pkill -f qemu-system-x86_64 2>/dev/null || true
    
    echo "🧹 Cleaning up QEMU sockets..."
    rm -f /tmp/qemu-monitor.sock
    
    echo "✅ Network cleanup complete"
    """

    try:
        result = remote_execute(config, cleanup_script)
        if "Network cleanup complete" in result.stdout:
            click.echo("✅ Network cleanup completed")
        else:
            click.echo("⚠️  Network cleanup may have had issues")
            if result.stderr:
                click.echo(f"Error details: {result.stderr}")
    except Exception as e:
        click.echo(f"❌ Network cleanup failed: {e}")


@network.command()
def diagnose():
    from .utils import format_table
    
    config = load_config()

    diagnostics = [
        ("systemd-detect-virt", "Virtualization"),
        ("which qemu-system-x86_64", "QEMU binary"),
        ("qemu-system-x86_64 --version | head -1", "QEMU version"),
        ("id -u", "User ID"),
    ]

    table_rows = []
    for cmd, description in diagnostics:
        try:
            result = remote_execute(config, cmd)
            stdout = result.stdout.strip() if result.stdout else ""
            
            if cmd == "systemd-detect-virt":
                if stdout == "none":
                    table_rows.append([description, "✅ Bare metal"])
                else:
                    table_rows.append([description, f"⚠️ {stdout or 'unknown'}"])
            elif cmd == "which qemu-system-x86_64":
                if stdout and "/qemu-system-x86_64" in stdout:
                    table_rows.append([description, "✅ Available"])
                else:
                    table_rows.append([description, "❌ Not found"])
            elif stdout:
                table_rows.append([description, f"✅ {stdout}"])
            else:
                table_rows.append([description, "❌ Failed"])
        except Exception:
            table_rows.append([description, "❌ Failed"])

    headers = ["🔍 QEMU Diagnostics", "Status"]
    click.echo(format_table(table_rows, headers))

    click.echo()
    
    # Check KVM support
    try:
        result = remote_execute(config, "test -e /dev/kvm && echo 'available' || echo 'missing'")
        click.echo(f"KVM device: {result.stdout.strip()}")
    except Exception:
        click.echo("KVM device: ❌ Failed to check")

    # Check TDX support
    try:
        result = remote_execute(config, "grep -i tdx /proc/cpuinfo | head -1 || echo 'not found'")
        if "not found" not in result.stdout and result.stdout.strip():
            click.echo(f"TDX support: ✅ {result.stdout.strip()}")
        else:
            click.echo("TDX support: ❌ Not available")
    except Exception:
        click.echo("TDX support: ❌ Failed to check")

    # Check port availability
    try:
        result = remote_execute(config, f"netstat -tlnp 2>/dev/null | grep :{HOST_SSH_PORT} || echo 'available'")
        if "available" in result.stdout:
            click.echo(f"Port {HOST_SSH_PORT}: ✅ Available for SSH forwarding")
        else:
            click.echo(f"Port {HOST_SSH_PORT}: ⚠️ In use")
    except Exception:
        click.echo(f"Port {HOST_SSH_PORT}: ❌ Failed to check")


def setup_host_networking():
    """QEMU user networking requires no setup"""
    click.echo("✅ QEMU user networking ready")
    return True


def verify_network_ready():
    """QEMU user networking is always ready"""
    return True
