"""Network management commands for Guardian CLI"""

import click
import subprocess
import time
import os
from .config import get_config
from .utils import remote_execute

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
    from .utils import format_table
    
    config = get_config().get()

    # Check TAP device status  
    tap_status = (lambda: "✅ UP" if (lambda r: r.returncode == 0 and "state UP" in r.stdout)(remote_execute(config, f"ip addr show {TAP_NAME}")) else "❌ Down")() or "❌ Not found"

    table_rows = [
        ["TAP Interface", TAP_NAME, f"{TAP_IP}{SUBNET_MASK}"],
        ["Guest IP", GUEST_IP, "VM network address"],
        ["TAP Status", tap_status, "Interface state"]
    ]

    headers = ["🌐 Network Configuration", "Value", "Description"]
    click.echo(format_table(table_rows, headers))


@network.command()
def cleanup():
    """Enhanced network configuration cleanup"""
    config = get_config().get()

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
        result = remote_execute(config, cleanup_script)
        if "Enhanced network cleanup complete" in result.stdout:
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
    
    config = get_config().get()

    diagnostics = [
        ("systemd-detect-virt", "Virtualization"),
        ("test -e /dev/net/tun && echo 'exists' || echo 'missing'", "TUN device"),
        ("cat /proc/sys/net/ipv4/ip_forward", "IP forwarding"),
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
            elif stdout:
                table_rows.append([description, f"✅ {stdout}"])
            else:
                table_rows.append([description, "❌ Failed"])
        except Exception:
            table_rows.append([description, "❌ Failed"])

    headers = ["🔍 Network Diagnostics", "Status"]
    click.echo(format_table(table_rows, headers))

    click.echo()
    try:
        result = remote_execute(config, "lsmod | grep tun || echo 'not loaded'")
        click.echo(f"TUN module: {result.stdout.strip()}")
    except Exception:
        click.echo("TUN module: ❌ Failed to check")

    try:
        result = remote_execute(config, f"ip link show {TAP_NAME} 2>/dev/null || echo 'not found'")
        click.echo(f"TAP {TAP_NAME}: {result.stdout.strip()}")
    except Exception:
        click.echo(f"TAP {TAP_NAME}: ❌ Failed to check")

    try:
        result = remote_execute(config, "sudo nft list table firecracker 2>/dev/null || echo 'not found'")
        if result.stdout.strip() and "not found" not in result.stdout:
            click.echo()
            click.echo("Firewall rules:")
            click.echo(result.stdout)
        else:
            click.echo("Firewall: ❌ Not configured")
    except Exception:
        click.echo("Firewall: ❌ Failed to check")


def setup_host_networking():
    """Setup Firecracker networking"""
    config = get_config().get()
    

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
        result = remote_execute(config, setup_script)
        stdout, stderr = result.stdout, result.stderr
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
    config = get_config().get()
    

    try:
        result = remote_execute(config, f"ip addr show {TAP_NAME}")
        stdout, stderr = result.stdout, result.stderr
        return not stderr and "state UP" in stdout and TAP_IP in stdout
    except Exception:
        return False
