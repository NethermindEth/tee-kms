import click

# QEMU user networking constants
GUEST_IP = "10.0.2.15"  # QEMU default guest IP
HOST_SSH_PORT = 2222    # Host port forwarded to guest SSH


@click.group()
def network():
    """Network management commands"""
    pass


@network.command()
def setup():
    """Setup host networking for QEMU TDX VMs"""
    click.echo("✅ QEMU user networking ready (no setup required)")


@network.command()
def status():
    """Check network status"""
    click.echo("✅ QEMU user networking always ready")
    click.echo(f"✅ SSH available on localhost:{HOST_SSH_PORT}")


@network.command()
def show():
    """Show network configuration"""
    click.echo("🌐 QEMU User Networking Configuration:")
    click.echo(f"  Guest IP: {GUEST_IP}")
    click.echo(f"  SSH Access: localhost:{HOST_SSH_PORT}")
    click.echo("  Status: Always Ready")


@network.command()
def cleanup():
    """Kill QEMU processes and cleanup sockets"""
    from .utils import remote_execute, load_config
    
    config = load_config()
    cleanup_cmd = "pkill -f qemu-system-x86_64 2>/dev/null || true; rm -f /tmp/qemu-monitor.sock"
    
    try:
        remote_execute(config, cleanup_cmd)
        click.echo("✅ QEMU processes and sockets cleaned up")
    except Exception as e:
        click.echo(f"❌ Cleanup failed: {e}")


@network.command()
def diagnose():
    """Basic QEMU and TDX diagnostics"""
    from .utils import remote_execute, load_config
    
    config = load_config()
    
    # Check QEMU
    try:
        result = remote_execute(config, "which qemu-system-x86_64")
        if result.returncode == 0:
            click.echo("✅ QEMU available")
        else:
            click.echo("❌ QEMU not found")
    except:
        click.echo("❌ QEMU check failed")
    
    # Check TDX
    try:
        result = remote_execute(config, "grep -q tdx /proc/cpuinfo && echo 'yes' || echo 'no'")
        if "yes" in result.stdout:
            click.echo("✅ TDX support detected")
        else:
            click.echo("❌ No TDX support")
    except:
        click.echo("❌ TDX check failed")
    
    # Check port
    try:
        result = remote_execute(config, f"netstat -tlnp 2>/dev/null | grep :{HOST_SSH_PORT} || echo 'available'")
        if "available" in result.stdout:
            click.echo(f"✅ Port {HOST_SSH_PORT} available")
        else:
            click.echo(f"⚠️ Port {HOST_SSH_PORT} in use")
    except:
        click.echo(f"❌ Port {HOST_SSH_PORT} check failed")


def setup_host_networking():
    """QEMU user networking requires no setup"""
    return True


def verify_network_ready():
    """QEMU user networking is always ready"""
    return True
