"""Network management commands for Guardian CLI"""

import click
import subprocess
import time
import os
from .config import get_config
from .connection_manager import get_connection_manager

# Network constants (following Firecracker docs)
TAP_NAME = "tap0"
TAP_IP = "172.16.0.1"
GUEST_IP = "172.16.0.2"
SUBNET_MASK = "/30"


@click.group()
def network():
    """Network management commands"""
    pass


@network.command()
def setup():
    """Setup host networking for TDX VMs"""
    if setup_host_networking():
        click.echo("🎉 Network setup completed successfully on remote host!")
    else:
        click.echo("❌ Network setup failed on remote host")


@network.command()
def status():
    """Check network status"""
    if verify_network_ready():
        click.echo("🎉 Network is ready for VM launch on remote host")
    else:
        click.echo("❌ Network is not ready on remote host")
        click.echo("Run 'guardian network setup' to configure networking")


@network.command()
def show():
    """Show network configuration"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)

    click.echo("🌐 Network Configuration")
    click.echo(f"TAP: {TAP_NAME} ({TAP_IP}{SUBNET_MASK})")
    click.echo(f"Guest: {GUEST_IP}")

    # Simple status check
    try:
        stdout, stderr = conn_manager.execute_command(f"ip addr show {TAP_NAME}")
        if not stderr and "state UP" in stdout:
            click.echo("✅ TAP device is UP")
        else:
            click.echo("❌ TAP device not ready")
    except Exception:
        click.echo("❌ TAP device not found")


@network.command()
def cleanup():
    """Enhanced network configuration cleanup"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)

    click.echo("🌐 Enhanced network cleanup...")

    cleanup_script = f"""
    # 1. Kill any processes using the TAP interface
    echo "🔥 Killing processes using TAP interface..."
    lsof /dev/net/tun 2>/dev/null | grep firecracker | awk '{{print $2}}' | xargs -r kill -9 2>/dev/null || true
    
    # 2. Remove firewall rules
    echo "🛡️  Removing firewall rules..."
    sudo nft delete table firecracker 2>/dev/null || true
    
    # 3. Delete TAP interface (complete release)
    echo "🌐 Deleting TAP interface..."
    sudo ip link delete {TAP_NAME} 2>/dev/null || true
    
    # 4. Clean up any remaining Firecracker sockets
    echo "🧹 Cleaning up Firecracker sockets..."
    rm -f /tmp/firecracker-*.socket
    
    echo "✅ Enhanced network cleanup complete"
    """

    try:
        stdout, stderr = conn_manager.execute_command(cleanup_script)
        if "Enhanced network cleanup complete" in stdout:
            click.echo("✅ Network cleanup completed")
        else:
            click.echo("⚠️  Network cleanup may have had issues")
            if stderr:
                click.echo(f"Error details: {stderr}")
    except Exception as e:
        click.echo(f"❌ Network cleanup failed: {e}")


@network.command()
def diagnose():
    """Simple network diagnostics"""
    from rich.console import Console
    from rich.table import Table

    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)

    console = Console()
    table = Table(title="🔍 Network Diagnostics")
    table.add_column("Check", style="cyan")
    table.add_column("Status", style="bold")
    table.add_column("Result", style="dim")

    # Simple list of diagnostic commands
    diagnostics = [
        ("systemd-detect-virt", "Virtualization"),
        ("test -e /dev/net/tun && echo 'exists' || echo 'missing'", "TUN device"),
        ("lsmod | grep tun || echo 'not loaded'", "TUN module"),
        (f"ip link show {TAP_NAME} 2>/dev/null || echo 'not found'", f"TAP {TAP_NAME}"),
        ("cat /proc/sys/net/ipv4/ip_forward", "IP forwarding"),
        ("sudo nft list table firecracker 2>/dev/null || echo 'not found'", "Firewall rules"),
        ("id -u", "User ID"),
    ]

    for cmd, description in diagnostics:
        try:
            stdout, stderr = conn_manager.execute_command(cmd)

            if cmd == "systemd-detect-virt":
                virt_type = stdout.strip() if stdout else "unknown"
                if virt_type == "none":
                    status = "[green]✅ Bare metal[/green]"
                    result = "Physical/VM host"
                else:
                    status = "[yellow]⚠️ Virtualized[/yellow]"
                    result = virt_type
            else:
                if stdout.strip():
                    status = "[green]✅ OK[/green]"
                    result = stdout.strip()
                elif stderr.strip():
                    status = "[red]❌ Error[/red]"
                    result = stderr.strip()
                else:
                    status = "[yellow]⚠️ Unknown[/yellow]"
                    result = "No output"

        except Exception as e:
            status = "[red]❌ Failed[/red]"
            result = str(e)

        table.add_row(description, status, result)

    console.print(table)


def setup_host_networking():
    """Setup Firecracker networking"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)

    click.echo("🌐 Setting up networking...")

    # Simple setup script
    setup_script = f"""
    # Load TUN module
    sudo modprobe tun
    
    # Create TAP device
    sudo ip link delete {TAP_NAME} 2>/dev/null || true
    sudo ip tuntap add {TAP_NAME} mode tap
    sudo ip addr add {TAP_IP}{SUBNET_MASK} dev {TAP_NAME}
    sudo ip link set {TAP_NAME} up
    
    # Enable forwarding
    sudo sysctl -w net.ipv4.ip_forward=1
    
    # Get main interface
    MAIN_IF=$(ip route get 8.8.8.8 | grep -oP 'dev \\K\\S+')
    
    # Setup nftables
    sudo nft delete table firecracker 2>/dev/null || true
    sudo nft add table firecracker
    sudo nft 'add chain firecracker postrouting {{ type nat hook postrouting priority srcnat; policy accept; }}'
    sudo nft 'add chain firecracker filter {{ type filter hook forward priority filter; policy accept; }}'
    sudo nft add rule firecracker postrouting ip saddr {GUEST_IP} oifname $MAIN_IF counter masquerade
    sudo nft add rule firecracker filter iifname {TAP_NAME} oifname $MAIN_IF accept
    
    echo "Setup complete"
    """

    try:
        stdout, stderr = conn_manager.execute_command(setup_script)
        if "Setup complete" in stdout:
            click.echo("✅ Network setup completed")
            return True
        else:
            click.echo(f"❌ Setup failed: {stderr}")
            return False
    except Exception as e:
        click.echo(f"❌ Setup failed: {e}")
        return False


def verify_network_ready():
    """Check if network is ready"""
    config_manager = get_config()
    if not config_manager.exists():
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)

    try:
        stdout, stderr = conn_manager.execute_command(f"ip addr show {TAP_NAME}")
        return not stderr and "state UP" in stdout and TAP_IP in stdout
    except Exception:
        return False
