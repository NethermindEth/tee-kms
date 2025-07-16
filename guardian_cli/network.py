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
    """Show detailed network configuration"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)

    click.echo("🌐 Firecracker Network Configuration (Remote Host)")
    click.echo("=" * 50)

    # TAP Device Status
    click.echo("\n📡 TAP Device:")
    try:
        stdout, stderr = conn_manager.execute_command(f"ip addr show {TAP_NAME}")
        if not stderr:
            lines = stdout.strip().split("\n")
            for line in lines:
                if TAP_NAME in line or "inet " in line or "state " in line:
                    click.echo(f"   {line.strip()}")
        else:
            click.echo(f"   ❌ {TAP_NAME} not found")
    except Exception:
        click.echo(f"   ❌ {TAP_NAME} not found")

    # IP Forwarding
    click.echo("\n🔄 IP Forwarding:")
    try:
        stdout, stderr = conn_manager.execute_command("cat /proc/sys/net/ipv4/ip_forward")
        if not stderr:
            forwarding = stdout.strip()
            status = "✅ Enabled" if forwarding == "1" else "❌ Disabled"
            click.echo(f"   {status}")
        else:
            click.echo("   ❌ Cannot check")
    except Exception:
        click.echo("   ❌ Cannot check")

    # nftables Configuration
    click.echo("\n🔥 nftables (Modern):")
    try:
        stdout, stderr = conn_manager.execute_command("sudo nft list table firecracker")
        if not stderr:
            click.echo("   ✅ firecracker table exists")
            # Show key rules
            if "masquerade" in stdout.lower():
                click.echo("   ✅ NAT masquerade rule configured")
            if TAP_NAME in stdout:
                click.echo(f"   ✅ Forward rule for {TAP_NAME} configured")
        else:
            click.echo("   ❌ firecracker table not found")
    except Exception:
        click.echo("   ❌ firecracker table not found")

    # Legacy iptables check
    click.echo("\n🔧 Legacy iptables:")
    try:
        stdout, stderr = conn_manager.execute_command("sudo iptables -t nat -L POSTROUTING")
        if not stderr and GUEST_IP in stdout:
            click.echo("   ⚠️  Legacy iptables rules detected")
        else:
            click.echo("   ✅ No conflicting legacy rules")
    except Exception:
        click.echo("   ✅ No conflicting legacy rules")

    # Main Interface
    click.echo("\n🌍 Main Interface:")
    try:
        stdout, stderr = conn_manager.execute_command("ip route get 8.8.8.8")
        if not stderr:
            for part in stdout.split():
                if part == "dev":
                    idx = stdout.split().index(part)
                    if idx + 1 < len(stdout.split()):
                        main_iface = stdout.split()[idx + 1]
                        click.echo(f"   Interface: {main_iface}")
                        break
    except Exception:
        pass

    # Connectivity Test
    click.echo("\n🔗 Connectivity:")
    try:
        stdout, stderr = conn_manager.execute_command(f"ping -c 1 -W 2 {TAP_IP}")
        if not stderr:
            click.echo(f"   ✅ TAP gateway {TAP_IP} reachable")
        else:
            click.echo(f"   ❌ TAP gateway {TAP_IP} unreachable")
    except Exception:
        click.echo(f"   ❌ TAP gateway {TAP_IP} unreachable")

    click.echo("\n" + "=" * 50)
    click.echo("💡 Configuration Summary:")
    click.echo(f"   TAP Device: {TAP_NAME} ({TAP_IP}{SUBNET_MASK})")
    click.echo(f"   Guest IP: {GUEST_IP}")
    click.echo(f"   Firewall: nftables (recommended)")
    click.echo(f"   Status: {'✅ Ready' if verify_network_ready() else '❌ Not Ready'}")


@network.command()
def cleanup():
    """Clean network configuration (nftables and legacy iptables)"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)

    def run_cmd(cmd, description):
        try:
            stdout, stderr = conn_manager.execute_command(f"sudo {cmd}")
            if not stderr:
                click.echo(f"✅ {description}")
            else:
                click.echo(f"⚠️  {description} (may not exist)")
        except Exception:
            click.echo(f"⚠️  {description} (may not exist)")

    click.echo("🧹 Cleaning up network configuration on remote host...")

    # Remove nftables firecracker table (modern approach)
    run_cmd("nft delete table firecracker", "Remove nftables firecracker table")

    # Remove legacy iptables rules (for backward compatibility)
    run_cmd(f"iptables -t nat -D POSTROUTING -s {GUEST_IP}/32 -j MASQUERADE", "Remove legacy NAT rule")
    run_cmd(f"iptables -D FORWARD -i {TAP_NAME} -j ACCEPT", "Remove legacy forward rule")
    run_cmd(
        f"iptables -D FORWARD -o {TAP_NAME} -m state --state RELATED,ESTABLISHED -j ACCEPT", "Remove legacy return rule"
    )

    # Remove TAP device
    run_cmd(f"ip link delete {TAP_NAME}", f"Remove TAP device {TAP_NAME}")

    # Disable IP forwarding if no other VMs are running
    click.echo("⚠️  IP forwarding left enabled (may be used by other services)")

    click.echo("✅ Network cleanup completed")


@network.command()
def diagnose():
    """Comprehensive host network diagnostics"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)

    click.echo("🔍 Remote Host Network Diagnostics")
    click.echo("=" * 50)

    def check_cmd(cmd, success_msg, fail_msg):
        """Run command on remote host and return success status"""
        try:
            stdout, stderr = conn_manager.execute_command(cmd)
            if not stderr:
                click.echo(f"✅ {success_msg}")
                return True, stdout.strip()
            else:
                click.echo(f"❌ {fail_msg}")
                return False, stderr.strip()
        except Exception as e:
            click.echo(f"❌ {fail_msg}")
            return False, str(e)

    # 1. System Environment
    click.echo("\n📋 System Environment:")

    # Check if running in container (on remote host)
    try:
        stdout, stderr = conn_manager.execute_command("test -f /.dockerenv")
        if not stderr:
            click.echo("⚠️  Remote host running in Docker container")
        else:
            stdout, stderr = conn_manager.execute_command("test -f /proc/vz")
            if not stderr:
                click.echo("⚠️  Remote host running in OpenVZ container")
            else:
                click.echo("✅ Remote host running on bare metal/VM")
    except Exception:
        click.echo("✅ Remote host running on bare metal/VM")

    # Check virtualization
    success, output = check_cmd("systemd-detect-virt", "Virtualization detected", "No virtualization")
    if success and output != "none":
        click.echo(f"   Type: {output}")

    # 2. Kernel TUN Support
    click.echo("\n🔧 Kernel TUN Support:")

    # Check if TUN is built-in or module
    success, _ = check_cmd(
        "grep -q '^CONFIG_TUN=y' /boot/config-$(uname -r) 2>/dev/null", "TUN built into kernel", "TUN not built-in"
    )
    if not success:
        success, _ = check_cmd(
            "grep -q '^CONFIG_TUN=m' /boot/config-$(uname -r) 2>/dev/null",
            "TUN available as module",
            "TUN config not found",
        )

    # Check TUN module status
    success, _ = check_cmd("lsmod | grep -q '^tun'", "TUN module loaded", "TUN module not in lsmod")

    # Check device node (on remote host)
    try:
        stdout, stderr = conn_manager.execute_command("test -e /dev/net/tun")
        if not stderr:
            click.echo("✅ /dev/net/tun device exists on remote host")
            # Check permissions
            stdout, stderr = conn_manager.execute_command("stat -c '%a' /dev/net/tun")
            if not stderr:
                click.echo(f"   Permissions: {stdout.strip()}")
        else:
            click.echo("❌ /dev/net/tun device missing on remote host")
    except Exception:
        click.echo("❌ /dev/net/tun device missing on remote host")

    # Test TUN functionality
    success, output = check_cmd(
        "python3 -c \"import fcntl; f=open('/dev/net/tun','r+b'); print('TUN accessible')\"",
        "TUN device accessible",
        "TUN device not accessible",
    )

    # 3. Network Managers
    click.echo("\n🌐 Network Manager Status:")

    # Check NetworkManager
    success, _ = check_cmd("systemctl is-active NetworkManager", "NetworkManager active", "NetworkManager inactive")

    # Check systemd-networkd
    success, _ = check_cmd(
        "systemctl is-active systemd-networkd", "systemd-networkd active", "systemd-networkd inactive"
    )

    # 4. Current TAP Status
    click.echo("\n🔌 Current TAP Interface:")

    try:
        stdout, stderr = conn_manager.execute_command(f"ip link show {TAP_NAME}")
        if not stderr:
            if "state UP" in stdout:
                click.echo(f"✅ {TAP_NAME} exists and is UP")
            else:
                click.echo(f"⚠️  {TAP_NAME} exists but is DOWN")

            # Show IP configuration
            stdout, stderr = conn_manager.execute_command(f"ip addr show {TAP_NAME}")
            if not stderr and TAP_IP in stdout:
                click.echo(f"✅ {TAP_NAME} has correct IP {TAP_IP}")
            else:
                click.echo(f"❌ {TAP_NAME} missing IP {TAP_IP}")
        else:
            click.echo(f"❌ {TAP_NAME} interface not found")
    except Exception:
        click.echo(f"❌ {TAP_NAME} interface not found")

    # 5. Capabilities and Security
    click.echo("\n🔒 Security Context:")

    # Check if running as root (on remote host)
    success, output = check_cmd("id -u", "Check user ID", "Cannot check user ID")
    if success and output.strip() == "0":
        click.echo("✅ Running as root on remote host")
    else:
        click.echo("⚠️  Not running as root on remote host")
        # Check capabilities
        success, output = check_cmd("getcap $(which python3)", "Python capabilities", "No Python capabilities")

    # Check SELinux
    success, output = check_cmd("getenforce", "SELinux status", "SELinux not available")
    if success and output != "Disabled":
        click.echo(f"⚠️  SELinux enabled: {output}")

    # 6. Firewall Configuration
    click.echo("\n🔥 Firewall Configuration:")

    # Check nftables availability
    success, _ = check_cmd("which nft", "nftables (nft) available", "nftables not installed")
    if success:
        # Check nftables service
        success, _ = check_cmd("systemctl is-active nftables", "nftables service active", "nftables service inactive")

        # Check firecracker table
        success, output = check_cmd(
            "sudo nft list table firecracker", "firecracker table exists", "firecracker table not found"
        )
        if success:
            if "masquerade" in output.lower():
                click.echo("✅ NAT masquerade rule configured")
            else:
                click.echo("❌ NAT masquerade rule missing")

            if TAP_NAME in output:
                click.echo(f"✅ Forward rule for {TAP_NAME} configured")
            else:
                click.echo(f"❌ Forward rule for {TAP_NAME} missing")

    # Check legacy iptables conflicts
    success, output = check_cmd(
        "sudo iptables -t nat -L POSTROUTING", "Check legacy iptables NAT", "Cannot check iptables"
    )
    if success and GUEST_IP in output:
        click.echo("⚠️  Legacy iptables rules detected (may conflict)")

    # 7. Functional Test
    click.echo("\n🧪 Functional Test:")

    # Try to create a temporary TAP device
    test_tap = "test-tap-diag"
    success, _ = check_cmd(
        f"sudo ip tuntap add {test_tap} mode tap",
        f"Can create TAP device {test_tap}",
        f"Cannot create TAP device {test_tap}",
    )
    if success:
        # Clean up
        try:
            conn_manager.execute_command(f"sudo ip link delete {test_tap}")
            click.echo(f"✅ TAP creation/deletion works")
        except Exception:
            pass

    click.echo("\n" + "=" * 50)
    click.echo("💡 If issues persist, check:")
    click.echo("   - Kernel modules: modprobe tun")
    click.echo("   - Permissions: sudo access")
    click.echo("   - Container limits: --cap-add=NET_ADMIN")
    click.echo("   - SELinux policies: setsebool -P container_use_devices=true")
    click.echo("   - Install nftables: sudo apt install nftables")
    click.echo("   - Clean legacy rules: guardian network cleanup")


def setup_host_networking():
    """Modern nftables-based network setup for Firecracker VMs (following official recommendations)"""

    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)

    def run_cmd(cmd, description, ignore_errors=False):
        """Run command on remote host with simple error handling"""
        try:
            stdout, stderr = conn_manager.execute_command(f"sudo {cmd}")
            if stderr and not ignore_errors:
                click.echo(f"❌ {description} failed: {stderr.strip()}")
                return False
            click.echo(f"✅ {description}")
            return True
        except Exception as e:
            if not ignore_errors:
                click.echo(f"❌ {description} failed: {e}")
                return False
            return True

    def check_nft_available():
        """Check if nftables is available on remote host"""
        try:
            stdout, stderr = conn_manager.execute_command("which nft")
            return not stderr
        except:
            return False

    click.echo("🌐 Setting up Firecracker networking (nftables) on remote host...")

    # Check nftables availability
    if not check_nft_available():
        click.echo("❌ nftables (nft) not available on remote host. Install with: sudo apt install nftables")
        return False

    # 1. Ensure TUN module is loaded
    if not run_cmd("modprobe tun", "Load TUN module"):
        return False

    # 2. Create TAP device (delete first if exists)
    run_cmd(f"ip link delete {TAP_NAME}", "Clean existing TAP device", ignore_errors=True)
    if not run_cmd(f"ip tuntap add {TAP_NAME} mode tap", f"Create TAP device {TAP_NAME}"):
        return False

    # 3. Configure and bring up TAP device
    if not run_cmd(f"ip addr add {TAP_IP}{SUBNET_MASK} dev {TAP_NAME}", "Configure TAP IP"):
        return False
    if not run_cmd(f"ip link set {TAP_NAME} up", "Bring up TAP device"):
        return False

    # 4. Enable IP forwarding
    if not run_cmd("sysctl -w net.ipv4.ip_forward=1", "Enable IP forwarding"):
        return False

    # 5. Get main interface (simple detection)
    try:
        stdout, stderr = conn_manager.execute_command("ip route get 8.8.8.8")
        if stderr:
            click.echo("❌ Cannot detect main network interface")
            return False
    except Exception as e:
        click.echo("❌ Cannot detect main network interface")
        return False

    # Extract interface from route output
    main_iface = None
    for part in stdout.split():
        if part == "dev":
            idx = stdout.split().index(part)
            if idx + 1 < len(stdout.split()):
                main_iface = stdout.split()[idx + 1]
                break

    if not main_iface:
        click.echo("❌ Cannot determine main network interface")
        return False

    click.echo(f"✅ Main interface: {main_iface}")

    # 6. Setup nftables (modern Firecracker approach)
    # Clean up any existing firecracker table
    run_cmd("nft delete table firecracker", "Remove old firecracker table", ignore_errors=True)

    # Create firecracker table and chains
    if not run_cmd("nft add table firecracker", "Create firecracker table"):
        return False

    if not run_cmd(
        "nft 'add chain firecracker postrouting { type nat hook postrouting priority srcnat; policy accept; }'",
        "Create postrouting chain",
    ):
        return False

    if not run_cmd(
        "nft 'add chain firecracker filter { type filter hook forward priority filter; policy accept; }'",
        "Create filter chain",
    ):
        return False

    # Add NAT rule for guest IP
    if not run_cmd(
        f"nft add rule firecracker postrouting ip saddr {GUEST_IP} oifname {main_iface} counter masquerade",
        "Setup NAT rule",
    ):
        return False

    # Add forward rule for TAP to main interface
    if not run_cmd(
        f"nft add rule firecracker filter iifname {TAP_NAME} oifname {main_iface} accept", "Setup forward rule"
    ):
        return False

    # 7. Enhanced validation
    time.sleep(1)  # Let interface settle

    # Check TAP device
    try:
        stdout, stderr = conn_manager.execute_command(f"ip addr show {TAP_NAME}")
        if stderr or TAP_IP not in stdout or "state UP" not in stdout:
            click.echo("❌ TAP interface validation failed")
            return False
    except Exception:
        click.echo("❌ TAP interface validation failed")
        return False

    # Check nftables rules
    try:
        stdout, stderr = conn_manager.execute_command("sudo nft list table firecracker")
        if stderr:
            click.echo("❌ nftables rules validation failed")
            return False
    except Exception:
        click.echo("❌ nftables rules validation failed")
        return False

    # Test connectivity to TAP gateway
    try:
        stdout, stderr = conn_manager.execute_command(f"ping -c 1 -W 2 {TAP_IP}")
        if stderr:
            click.echo("❌ TAP connectivity test failed")
            return False
    except Exception:
        click.echo("❌ TAP connectivity test failed")
        return False

    click.echo("🎉 Modern nftables network setup completed successfully!")
    click.echo(f"📋 Configuration:")
    click.echo(f"   TAP Device: {TAP_NAME} ({TAP_IP}{SUBNET_MASK})")
    click.echo(f"   Guest IP: {GUEST_IP}")
    click.echo(f"   Main Interface: {main_iface}")
    click.echo(f"   Firewall: nftables (firecracker table)")
    return True


def verify_network_ready():
    """Enhanced network readiness check for nftables setup"""

    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)

    # Check TAP device exists and is up
    try:
        stdout, stderr = conn_manager.execute_command(f"ip addr show {TAP_NAME}")
        if stderr:
            click.echo(f"❌ TAP device {TAP_NAME} not found")
            return False

        if TAP_IP not in stdout:
            click.echo(f"❌ TAP device missing IP {TAP_IP}")
            return False

        if "state UP" not in stdout:
            click.echo(f"❌ TAP device {TAP_NAME} is not up")
            return False
    except Exception:
        click.echo(f"❌ TAP device {TAP_NAME} not found")
        return False

    # Check IP forwarding
    try:
        stdout, stderr = conn_manager.execute_command("cat /proc/sys/net/ipv4/ip_forward")
        if stderr or stdout.strip() != "1":
            click.echo("❌ IP forwarding not enabled")
            return False
    except Exception:
        click.echo("❌ Cannot check IP forwarding")
        return False

    # Check nftables firecracker table exists
    try:
        stdout, stderr = conn_manager.execute_command("sudo nft list table firecracker")
        if stderr:
            click.echo("❌ nftables firecracker table not found")
            return False
    except Exception:
        click.echo("❌ nftables firecracker table not found")
        return False

    # Check for required rules
    if "masquerade" not in stdout.lower():
        click.echo("❌ NAT masquerade rule not found")
        return False

    if TAP_NAME not in stdout:
        click.echo(f"❌ TAP forward rule for {TAP_NAME} not found")
        return False

    # Test TAP connectivity
    try:
        stdout, stderr = conn_manager.execute_command(f"ping -c 1 -W 2 {TAP_IP}")
        if stderr:
            click.echo(f"❌ Cannot ping TAP gateway {TAP_IP}")
            return False
    except Exception:
        click.echo(f"❌ Cannot ping TAP gateway {TAP_IP}")
        return False

    click.echo("✅ Network ready (nftables)")
    return True
