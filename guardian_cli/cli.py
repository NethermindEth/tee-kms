"""Main CLI interface for Guardian"""

import click
import subprocess
import tempfile
import os
import time
from .setup import GuardianSetup
from .config import GuardianConfig, get_config
from .connection_manager import get_connection_manager
from .rich_display import create_rich_display

# Test VM constants
TEST_VM_NAME = "test-vm"
TEST_VM_IP = "192.168.100.50"

# Network constants (following Firecracker docs)
TAP_NAME = "tap0"
TAP_IP = "172.16.0.1"
GUEST_IP = "172.16.0.2"
SUBNET_MASK = "/30"
SSH_PORT = "2222"


@click.group()
def cli():
    """Guardian - TDX Development CLI"""
    pass


@cli.command()
def setup():
    """Interactive setup wizard"""
    setup_wizard = GuardianSetup()
    setup_wizard.run_setup()


@cli.command()
def config():
    """Show current configuration"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    click.echo(f"Host: {config['remote']['host']}")
    click.echo(f"User: {config['remote']['username']}")
    click.echo(f"Workspace: {config['paths']['workspace']}")


@cli.group()
def network():
    """Network management commands"""
    pass


@network.command()
def setup():
    """Setup host networking for TDX VMs"""
    if setup_host_networking():
        click.echo("🎉 Network setup completed successfully!")
    else:
        click.echo("❌ Network setup failed")


@network.command()
def status():
    """Check network status"""
    if verify_network_ready():
        click.echo("🎉 Network is ready for VM launch")
    else:
        click.echo("❌ Network is not ready")
        click.echo("Run 'guardian network setup' to configure networking")


@network.command()
def show():
    """Show detailed network configuration"""
    click.echo("🌐 Firecracker Network Configuration")
    click.echo("=" * 50)

    # TAP Device Status
    click.echo("\n📡 TAP Device:")
    result = subprocess.run(["ip", "addr", "show", TAP_NAME], capture_output=True, text=True)
    if result.returncode == 0:
        lines = result.stdout.strip().split("\n")
        for line in lines:
            if TAP_NAME in line or "inet " in line or "state " in line:
                click.echo(f"   {line.strip()}")
    else:
        click.echo(f"   ❌ {TAP_NAME} not found")

    # IP Forwarding
    click.echo("\n🔄 IP Forwarding:")
    try:
        with open("/proc/sys/net/ipv4/ip_forward", "r") as f:
            forwarding = f.read().strip()
            status = "✅ Enabled" if forwarding == "1" else "❌ Disabled"
            click.echo(f"   {status}")
    except:
        click.echo("   ❌ Cannot check")

    # nftables Configuration
    click.echo("\n🔥 nftables (Modern):")
    result = subprocess.run(["sudo", "nft", "list", "table", "firecracker"], capture_output=True, text=True)
    if result.returncode == 0:
        click.echo("   ✅ firecracker table exists")
        # Show key rules
        if "masquerade" in result.stdout.lower():
            click.echo("   ✅ NAT masquerade rule configured")
        if TAP_NAME in result.stdout:
            click.echo(f"   ✅ Forward rule for {TAP_NAME} configured")
    else:
        click.echo("   ❌ firecracker table not found")

    # Legacy iptables check
    click.echo("\n🔧 Legacy iptables:")
    result = subprocess.run(["sudo", "iptables", "-t", "nat", "-L", "POSTROUTING"], capture_output=True, text=True)
    if result.returncode == 0 and GUEST_IP in result.stdout:
        click.echo("   ⚠️  Legacy iptables rules detected")
    else:
        click.echo("   ✅ No conflicting legacy rules")

    # Main Interface
    click.echo("\n🌍 Main Interface:")
    result = subprocess.run(["ip", "route", "get", "8.8.8.8"], capture_output=True, text=True)
    if result.returncode == 0:
        for part in result.stdout.split():
            if part == "dev":
                idx = result.stdout.split().index(part)
                if idx + 1 < len(result.stdout.split()):
                    main_iface = result.stdout.split()[idx + 1]
                    click.echo(f"   Interface: {main_iface}")
                    break

    # Connectivity Test
    click.echo("\n🔗 Connectivity:")
    result = subprocess.run(["ping", "-c", "1", "-W", "2", TAP_IP], capture_output=True, text=True)
    if result.returncode == 0:
        click.echo(f"   ✅ TAP gateway {TAP_IP} reachable")
    else:
        click.echo(f"   ❌ TAP gateway {TAP_IP} unreachable")

    click.echo("\n" + "=" * 50)
    click.echo("💡 Configuration Summary:")
    click.echo(f"   TAP Device: {TAP_NAME} ({TAP_IP}{SUBNET_MASK})")
    click.echo(f"   Guest IP: {GUEST_IP}")
    click.echo(f"   Firewall: nftables (recommended)")
    click.echo(f"   Status: {'✅ Ready' if verify_network_ready() else '❌ Not Ready'}")


def setup_host_networking():
    """Modern nftables-based network setup for Firecracker VMs (following official recommendations)"""

    def run_cmd(cmd, description, ignore_errors=False):
        """Run command with simple error handling"""
        result = subprocess.run(f"sudo {cmd}", shell=True, capture_output=True, text=True)
        if result.returncode != 0 and not ignore_errors:
            click.echo(f"❌ {description} failed: {result.stderr.strip()}")
            return False
        click.echo(f"✅ {description}")
        return True

    def check_nft_available():
        """Check if nftables is available"""
        result = subprocess.run("which nft", shell=True, capture_output=True)
        return result.returncode == 0

    click.echo("🌐 Setting up Firecracker networking (nftables)...")

    # Check nftables availability
    if not check_nft_available():
        click.echo("❌ nftables (nft) not available. Install with: sudo apt install nftables")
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
    result = subprocess.run(["ip", "route", "get", "8.8.8.8"], capture_output=True, text=True)
    if result.returncode != 0:
        click.echo("❌ Cannot detect main network interface")
        return False

    # Extract interface from route output
    main_iface = None
    for part in result.stdout.split():
        if part == "dev":
            idx = result.stdout.split().index(part)
            if idx + 1 < len(result.stdout.split()):
                main_iface = result.stdout.split()[idx + 1]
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
    result = subprocess.run(["ip", "addr", "show", TAP_NAME], capture_output=True, text=True)
    if result.returncode != 0 or TAP_IP not in result.stdout or "state UP" not in result.stdout:
        click.echo("❌ TAP interface validation failed")
        return False

    # Check nftables rules
    result = subprocess.run(["sudo", "nft", "list", "table", "firecracker"], capture_output=True, text=True)
    if result.returncode != 0:
        click.echo("❌ nftables rules validation failed")
        return False

    # Test connectivity to TAP gateway
    result = subprocess.run(["ping", "-c", "1", "-W", "2", TAP_IP], capture_output=True, text=True)
    if result.returncode != 0:
        click.echo("❌ TAP connectivity test failed")
        return False

    click.echo("🎉 Modern nftables network setup completed successfully!")
    click.echo(f"📋 Configuration:")
    click.echo(f"   TAP Device: {TAP_NAME} ({TAP_IP}{SUBNET_MASK})")
    click.echo(f"   Guest IP: {GUEST_IP}")
    click.echo(f"   Main Interface: {main_iface}")
    click.echo(f"   Firewall: nftables (firecracker table)")
    return True


@network.command()
def cleanup():
    """Clean network configuration (nftables and legacy iptables)"""

    def run_cmd(cmd, description):
        result = subprocess.run(f"sudo {cmd}", shell=True, capture_output=True, text=True)
        if result.returncode == 0:
            click.echo(f"✅ {description}")
        else:
            click.echo(f"⚠️  {description} (may not exist)")

    click.echo("🧹 Cleaning up network configuration...")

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


def verify_network_ready():
    """Enhanced network readiness check for nftables setup"""

    # Check TAP device exists and is up
    result = subprocess.run(["ip", "addr", "show", TAP_NAME], capture_output=True, text=True)
    if result.returncode != 0:
        click.echo(f"❌ TAP device {TAP_NAME} not found")
        return False

    if TAP_IP not in result.stdout:
        click.echo(f"❌ TAP device missing IP {TAP_IP}")
        return False

    if "state UP" not in result.stdout:
        click.echo(f"❌ TAP device {TAP_NAME} is not up")
        return False

    # Check IP forwarding
    try:
        with open("/proc/sys/net/ipv4/ip_forward", "r") as f:
            if f.read().strip() != "1":
                click.echo("❌ IP forwarding not enabled")
                return False
    except:
        click.echo("❌ Cannot check IP forwarding")
        return False

    # Check nftables firecracker table exists
    result = subprocess.run(["sudo", "nft", "list", "table", "firecracker"], capture_output=True, text=True)
    if result.returncode != 0:
        click.echo("❌ nftables firecracker table not found")
        return False

    # Check for required rules
    if "masquerade" not in result.stdout.lower():
        click.echo("❌ NAT masquerade rule not found")
        return False

    if TAP_NAME not in result.stdout:
        click.echo(f"❌ TAP forward rule for {TAP_NAME} not found")
        return False

    # Test TAP connectivity
    result = subprocess.run(["ping", "-c", "1", "-W", "2", TAP_IP], capture_output=True, text=True)
    if result.returncode != 0:
        click.echo(f"❌ Cannot ping TAP gateway {TAP_IP}")
        return False

    click.echo("✅ Network ready (nftables)")
    return True


def sync_and_ensure_test_vm(use_rich_display=False):
    """Sync code and ensure test VM is running with simplified Nix-only approach"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    if use_rich_display:
        display = create_rich_display()

        with display.live_display() as update:
            # Sync current state to remote
            display.start_step("Syncing code to remote host")
            if not sync_current_state():
                display.complete_step(success=False)
                return False
            display.complete_step(success=True)

            # Let nix handle rebuilds (nix caching makes this fast)
            build_cmd = f"""
            cd {workspace} &&
            
            echo "🔨 Building TDX test VM..."
            /nix/var/nix/profiles/default/bin/nix-build nix/test-vm.nix -o test-vm &&
            echo "✅ VM built: $(readlink test-vm)"
            """

            display.start_step("Building TDX test VM")
            try:
                display.run_command_streaming(conn_manager.execute_command_streaming(build_cmd), update)
                display.complete_step(success=True)
            except Exception as e:
                display.add_output(f"❌ Failed to build test VM: {e}", important=True)
                display.complete_step(success=False)
                return False

            # Verify network is ready after VM is built
            display.start_step("Verifying network configuration")
            if not verify_network_ready():
                display.add_output("❌ Network not ready. Setting up networking...", important=True)
                if not setup_host_networking():
                    display.add_output(
                        "❌ Failed to setup networking. Please run 'guardian network setup' manually.", important=True
                    )
                    display.complete_step(success=False)
                    return False
            display.complete_step(success=True)

            # Set up and start TDX test VM
            setup_cmd = f"""
            cd {workspace} &&
            echo "📁 Using VM files from: $(readlink test-vm)"
            mkdir -p test-vm-instance &&
            cd test-vm-instance &&
            
            # Copy files from nix result
            echo "📁 Setting up VM files..."
            rm -f vmlinux rootfs.img launch-firecracker-vm.sh 2>/dev/null || true &&
            
            if [ -f ../test-vm/vmlinux ]; then
                cp -L ../test-vm/vmlinux . && echo "✅ Copied vmlinux"
            else
                echo "❌ vmlinux not found in ../test-vm/"
                exit 1
            fi &&
            
            if [ -f ../test-vm/rootfs.img ]; then
                cp -L ../test-vm/rootfs.img . && echo "✅ Copied rootfs.img"
            else
                echo "❌ rootfs.img not found in ../test-vm/"
                exit 1
            fi &&
            
            if [ -f ../test-vm/launch-firecracker-vm.sh ]; then
                cp -L ../test-vm/launch-firecracker-vm.sh . && echo "✅ Copied launch script"
            else
                echo "❌ launch-firecracker-vm.sh not found in ../test-vm/"
                exit 1
            fi &&
            
            # Set permissions
            chmod 644 vmlinux rootfs.img &&
            chmod +x launch-firecracker-vm.sh &&
            
            # Kill existing VM if running
            if [ -f vm.pid ] && kill -0 $(cat vm.pid) 2>/dev/null; then
                echo "🔄 Stopping existing VM..."
                kill $(cat vm.pid) || true
                sleep 2
                rm -f vm.pid
            fi &&
            
            # Start Firecracker VM
            echo "🔥 Starting Firecracker VM..."
            ./launch-firecracker-vm.sh > vm.log 2>&1 &
            SHELL_PID=$!
            
            # Wait for actual Firecracker process to start
            sleep 2
            FIRECRACKER_PID=$(pgrep -f "firecracker.*api-sock" | head -1)
            if [ -n "$FIRECRACKER_PID" ]; then
                echo $FIRECRACKER_PID > vm.pid
                echo "✅ Firecracker started (PID: $FIRECRACKER_PID)"
            else
                echo "❌ Firecracker process not found"
                exit 1
            fi &&
            
            # Wait for SSH to be ready (direct connection to guest IP)
            echo "⏳ Waiting for VM to boot and SSH to be ready..."
            for i in {{1..30}}; do
                if ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null guardian@172.16.0.2 "echo 'ready'" 2>/dev/null; then
                    echo "✅ VM ready (attempt $i)"
                    break
                fi
                if [ $i -eq 30 ]; then
                    echo "❌ VM failed to start after 2.5 minutes"
                    echo "VM log:"
                    tail -20 vm.log
                    exit 1
                fi
                if [ $((i % 5)) -eq 0 ]; then
                    echo "Attempt $i/30: Still waiting..."
                fi
                sleep 5
            done
            """

            display.start_step("Setting up and starting TDX test VM")
            try:
                display.run_command_streaming(conn_manager.execute_command_streaming(setup_cmd), update)
                display.complete_step(success=True)
            except Exception as e:
                display.add_output(f"❌ Failed to setup test VM: {e}", important=True)
                display.complete_step(success=False)
                return False

            # Sync workspace to TDX test VM
            sync_cmd = f"""
            cd {workspace}/test-vm-instance &&
            rsync -avz --delete \
                --exclude target/ \
                --exclude .git/ \
                --exclude test-vm/ \
                --exclude test-vm-instance/ \
                -e "ssh -o StrictHostKeyChecking=no" \
                {workspace}/ guardian@172.16.0.2:/workspace/
            """

            display.start_step("Syncing code to test VM")
            try:
                stdout, stderr = conn_manager.execute_command(sync_cmd)
                if stderr and "error" in stderr.lower():
                    display.add_output(f"❌ Failed to sync to test VM: {stderr}", important=True)
                    display.complete_step(success=False)
                    return False
                display.add_output("✅ Code synced to test VM", important=True)
                display.complete_step(success=True)
                return True
            except Exception as e:
                display.add_output(f"❌ Test VM sync failed: {e}", important=True)
                display.complete_step(success=False)
                return False
    else:
        # Original implementation for backward compatibility
        # Sync current state to remote
        if not sync_current_state():
            return False

        # Let nix handle rebuilds (nix caching makes this fast)
        build_cmd = f"""
        cd {workspace} &&
        
        echo "🔨 Building TDX test VM..."
        /nix/var/nix/profiles/default/bin/nix-build nix/test-vm.nix -o test-vm &&
        echo "✅ VM built: $(readlink test-vm)"
        """

        click.echo("🔄 Checking VM build status on remote...")
        stdout, stderr = conn_manager.execute_command(build_cmd)
        click.echo(f"📤 Build stdout: {stdout}")
        if stderr and "error" in stderr.lower():
            click.echo(f"❌ Failed to build test VM: {stderr}")
            return False

        # Verify network is ready after VM is built
        click.echo("🌐 Verifying network configuration...")
        if not verify_network_ready():
            click.echo("❌ Network not ready. Setting up networking...")
            if not setup_host_networking():
                click.echo("❌ Failed to setup networking. Please run 'guardian network setup' manually.")
                return False

        # Set up and start TDX test VM
        setup_cmd = f"""
        cd {workspace} &&
        echo "📁 Using VM files from: $(readlink test-vm)"
        mkdir -p test-vm-instance &&
        cd test-vm-instance &&
        
        # Copy files from nix result
        echo "📁 Setting up VM files..."
        rm -f vmlinux rootfs.img launch-firecracker-vm.sh 2>/dev/null || true &&
        
        if [ -f ../test-vm/vmlinux ]; then
            cp -L ../test-vm/vmlinux . && echo "✅ Copied vmlinux"
        else
            echo "❌ vmlinux not found in ../test-vm/"
            exit 1
        fi &&
        
        if [ -f ../test-vm/rootfs.img ]; then
            cp -L ../test-vm/rootfs.img . && echo "✅ Copied rootfs.img"
        else
            echo "❌ rootfs.img not found in ../test-vm/"
            exit 1
        fi &&
        
        if [ -f ../test-vm/launch-firecracker-vm.sh ]; then
            cp -L ../test-vm/launch-firecracker-vm.sh . && echo "✅ Copied launch script"
        else
            echo "❌ launch-firecracker-vm.sh not found in ../test-vm/"
            exit 1
        fi &&
        
        # Set permissions
        chmod 644 vmlinux rootfs.img &&
        chmod +x launch-firecracker-vm.sh &&
        
        # Kill existing VM if running
        if [ -f vm.pid ] && kill -0 $(cat vm.pid) 2>/dev/null; then
            echo "🔄 Stopping existing VM..."
            kill $(cat vm.pid) || true
            sleep 2
            rm -f vm.pid
        fi &&
        
        # Start Firecracker VM
        echo "🔥 Starting Firecracker VM..."
        ./launch-firecracker-vm.sh > vm.log 2>&1 &
        SHELL_PID=$!
        
        # Wait for actual Firecracker process to start
        sleep 2
        FIRECRACKER_PID=$(pgrep -f "firecracker.*api-sock" | head -1)
        if [ -n "$FIRECRACKER_PID" ]; then
            echo $FIRECRACKER_PID > vm.pid
            echo "✅ Firecracker started (PID: $FIRECRACKER_PID)"
        else
            echo "❌ Firecracker process not found"
            exit 1
        fi &&
        
        # Wait for SSH to be ready (direct connection to guest IP)
        echo "⏳ Waiting for VM to boot and SSH to be ready..."
        for i in {{1..30}}; do
            if ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null guardian@172.16.0.2 "echo 'ready'" 2>/dev/null; then
                echo "✅ VM ready (attempt $i)"
                break
            fi
            if [ $i -eq 30 ]; then
                echo "❌ VM failed to start after 2.5 minutes"
                echo "VM log:"
                tail -20 vm.log
                exit 1
            fi
            if [ $((i % 5)) -eq 0 ]; then
                echo "Attempt $i/30: Still waiting..."
            fi
            sleep 5
        done
        """

        click.echo("🔄 Setting up and starting TDX test VM...")
        try:
            for line in conn_manager.execute_command_streaming(setup_cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Failed to setup test VM: {e}")
            return False

        # Sync workspace to TDX test VM
        sync_cmd = f"""
        cd {workspace}/test-vm-instance &&
        rsync -avz --delete \
            --exclude target/ \
            --exclude .git/ \
            --exclude test-vm/ \
            --exclude test-vm-instance/ \
            -e "ssh -o StrictHostKeyChecking=no" \
            {workspace}/ guardian@172.16.0.2:/workspace/
        """

        try:
            stdout, stderr = conn_manager.execute_command(sync_cmd)
            if stderr and "error" in stderr.lower():
                click.echo(f"❌ Failed to sync to test VM: {stderr}")
                return False
            click.echo("✅ Code synced to test VM")
            return True
        except Exception as e:
            click.echo(f"❌ Test VM sync failed: {e}")
            return False


@cli.command()
@click.argument("command", nargs=-1)
@click.option("--rich", is_flag=True, help="Use rich display interface")
def ssh(command, rich):
    """SSH into test VM for debugging"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    if command and rich:
        # Execute single command with rich display
        cmd_str = " ".join(command)
        ssh_cmd = f"""
        cd {workspace}/test-vm-instance &&
        ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no guardian@172.16.0.2 "{cmd_str}"
        """

        # Ensure test VM is running and synced
        if not sync_and_ensure_test_vm(use_rich_display=True):
            return

        display = create_rich_display()
        with display.live_display() as update:
            display.start_step(f"Executing command: {cmd_str}")
            try:
                display.run_command_streaming(conn_manager.execute_command_streaming(ssh_cmd), update)
                display.complete_step(success=True)
            except Exception as e:
                display.add_output(f"❌ Command failed: {e}", important=True)
                display.complete_step(success=False)
    elif command:
        # Execute single command without rich display
        # Ensure test VM is running and synced
        if not sync_and_ensure_test_vm():
            return

        cmd_str = " ".join(command)
        ssh_cmd = f"""
        cd {workspace}/test-vm-instance &&
        ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no guardian@172.16.0.2 "{cmd_str}"
        """

        try:
            for line in conn_manager.execute_command_streaming(ssh_cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Command failed: {e}")
    else:
        # Interactive SSH session (rich display not applicable)
        # Ensure test VM is running and synced
        if not sync_and_ensure_test_vm():
            return

        ssh_cmd = f"ssh -o StrictHostKeyChecking=no guardian@172.16.0.2"

        try:
            result = subprocess.run(
                [
                    "ssh",
                    "-t",
                    "-i",
                    config["remote"]["ssh_key"],
                    f"{config['remote']['username']}@{config['remote']['host']}",
                    ssh_cmd,
                ]
            )
            if result.returncode != 0:
                click.echo(f"❌ SSH session failed")
        except Exception as e:
            click.echo(f"❌ SSH failed: {e}")


# Test Commands
@cli.group()
def test():
    """Test execution"""
    pass


def sync_current_state():
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False
    config = config_manager.get()
    remote = config["remote"]
    workspace = config["paths"]["workspace"]
    conn_manager = get_connection_manager(config)

    try:
        if subprocess.run(["git", "rev-parse", "--git-dir"], capture_output=True).returncode != 0:
            click.echo("❌ Not in a git repository")
            return False

        merge_base = subprocess.run(["git", "merge-base", "HEAD", "origin/main"], capture_output=True, text=True)
        if merge_base.returncode != 0:
            merge_base = subprocess.run(["git", "merge-base", "HEAD", "origin/master"], capture_output=True, text=True)
        base = merge_base.stdout.strip() if merge_base.returncode == 0 else "HEAD"

        has_changes = bool(
            subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
        )
        local_head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()

        if base == local_head and not has_changes:
            return True

        with tempfile.TemporaryDirectory() as temp_dir:
            bundle_path = os.path.join(temp_dir, "sync.bundle")

            if has_changes:
                subprocess.run(["git", "add", "."], check=True)
                subprocess.run(["git", "commit", "-m", "temp sync"], check=True)

            bundle_range = f"{base}..HEAD" if base != "HEAD" else "HEAD"
            result = subprocess.run(
                ["git", "bundle", "create", bundle_path, bundle_range], capture_output=True, text=True
            )

            if has_changes:
                subprocess.run(["git", "reset", "HEAD~1"], check=True)

            if result.returncode != 0:
                click.echo(f"❌ Bundle failed: {result.stderr}")
                return False

            if (
                subprocess.run(
                    [
                        "scp",
                        "-i",
                        remote["ssh_key"],
                        bundle_path,
                        f"{remote['username']}@{remote['host']}:/tmp/sync.bundle",
                    ],
                    capture_output=True,
                ).returncode
                != 0
            ):
                click.echo("❌ Transfer failed")
                return False

            init_cmd = f"mkdir -p {workspace} && cd {workspace} && (git status >/dev/null 2>&1 || (git init && git config user.email guardian@localhost && git config user.name Guardian))"
            conn_manager.execute_command(init_cmd)

            pull_cmd = f"cd {workspace} && (git pull origin main 2>/dev/null || git pull origin master 2>/dev/null || true) && git checkout -f {base} 2>/dev/null || true"
            conn_manager.execute_command(pull_cmd)

            apply_cmd = f"cd {workspace} && git fetch /tmp/sync.bundle && git merge FETCH_HEAD && rm /tmp/sync.bundle"
            stdout, stderr = conn_manager.execute_command(apply_cmd)

            if stderr and "error" in stderr.lower():
                click.echo(f"❌ Apply failed: {stderr}")
                return False

            return True

    except subprocess.CalledProcessError as e:
        click.echo(f"❌ Git operation failed: {e}")
        return False
    except Exception as e:
        click.echo(f"❌ Sync failed: {e}")
        return False


@test.command()
@click.option("--rich", is_flag=True, help="Use rich display interface")
def unit(rich):
    """Run Rust unit tests in TDX test VM"""
    if rich:
        click.echo("🧪 Running unit tests in TDX test VM (firecracker) with rich display...")

        # Ensure test VM is running and synced
        if not sync_and_ensure_test_vm(use_rich_display=True):
            return

        config_manager = get_config()
        conn_manager = get_connection_manager(config_manager.get())
        workspace = config_manager.get_paths_config()["workspace"]

        # Run tests in TDX test VM with rich display
        test_cmd = f"""
        cd {workspace}/test-vm-instance &&
        ssh -o StrictHostKeyChecking=no guardian@172.16.0.2 "cd /workspace && cargo test --workspace"
        """

        display = create_rich_display()
        with display.live_display() as update:
            display.start_step("Running Rust unit tests in TDX test VM")
            try:
                display.run_command_streaming(conn_manager.execute_command_streaming(test_cmd), update)
                display.complete_step(success=True)
            except Exception as e:
                display.add_output(f"❌ Unit tests failed: {e}", important=True)
                display.complete_step(success=False)
    else:
        click.echo("🧪 Running unit tests in TDX test VM (firecracker)...")

        # Ensure test VM is running and synced
        if not sync_and_ensure_test_vm():
            return

        config_manager = get_config()
        conn_manager = get_connection_manager(config_manager.get())
        workspace = config_manager.get_paths_config()["workspace"]

        # Run tests in TDX test VM
        test_cmd = f"""
        cd {workspace}/test-vm-instance &&
        ssh -o StrictHostKeyChecking=no guardian@172.16.0.2 "cd /workspace && cargo test --workspace"
        """

        try:
            for line in conn_manager.execute_command_streaming(test_cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Unit tests failed: {e}")


@test.command()
@click.option("--file", help="Specific test file to run")
@click.option("--rich", is_flag=True, help="Use rich display interface")
def integration(file, rich):
    """Run Python integration tests against production cluster"""
    if rich:
        click.echo("🧪 Running integration tests against production cluster with rich display...")

        config_manager = get_config()
        conn_manager = get_connection_manager(config_manager.get())
        workspace = config_manager.get_paths_config()["workspace"]

        display = create_rich_display()
        with display.live_display() as update:
            # Sync code to remote
            display.start_step("Syncing code to remote host")
            if not sync_current_state():
                display.complete_step(success=False)
                return
            display.complete_step(success=True)

            # Start production cluster and run tests
            if file:
                cmd = f"""
                cd {workspace} &&
                echo "🚀 Starting production cluster..." &&
                ./scripts/setup-test-cluster.sh &&
                echo "🧪 Running integration tests..." &&
                GUARDIAN_TEST_VM=node1 python3 -m pytest tests/{file} -v &&
                echo "🛑 Stopping production cluster..." &&
                ./scripts/stop-test-cluster.sh
                """
                step_desc = f"Running integration tests for {file}"
            else:
                cmd = f"""
                cd {workspace} &&
                echo "🚀 Starting production cluster..." &&
                ./scripts/setup-test-cluster.sh &&
                echo "🧪 Running integration tests..." &&
                GUARDIAN_TEST_VM=node1 python3 -m pytest tests/ -v &&
                echo "🛑 Stopping production cluster..." &&
                ./scripts/stop-test-cluster.sh
                """
                step_desc = "Running all integration tests"

            display.start_step(step_desc)
            try:
                display.run_command_streaming(conn_manager.execute_command_streaming(cmd), update)
                display.complete_step(success=True)
            except Exception as e:
                display.add_output(f"❌ Integration tests failed: {e}", important=True)
                display.complete_step(success=False)
    else:
        click.echo("🧪 Running integration tests against production cluster...")

        config_manager = get_config()
        conn_manager = get_connection_manager(config_manager.get())
        workspace = config_manager.get_paths_config()["workspace"]

        # Sync code to remote
        if not sync_current_state():
            return

        # Start production cluster and run tests
        if file:
            cmd = f"""
            cd {workspace} &&
            echo "🚀 Starting production cluster..." &&
            ./scripts/setup-test-cluster.sh &&
            echo "🧪 Running integration tests..." &&
            GUARDIAN_TEST_VM=node1 python3 -m pytest tests/{file} -v &&
            echo "🛑 Stopping production cluster..." &&
            ./scripts/stop-test-cluster.sh
            """
        else:
            cmd = f"""
            cd {workspace} &&
            echo "🚀 Starting production cluster..." &&
            ./scripts/setup-test-cluster.sh &&
            echo "🧪 Running integration tests..." &&
            GUARDIAN_TEST_VM=node1 python3 -m pytest tests/ -v &&
            echo "🛑 Stopping production cluster..." &&
            ./scripts/stop-test-cluster.sh
            """

        try:
            for line in conn_manager.execute_command_streaming(cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Integration tests failed: {e}")


@test.command()
@click.option("--file", help="Specific chaos test file to run")
@click.option("--rich", is_flag=True, help="Use rich display interface")
def chaos(file, rich):
    """Run chaos tests against production cluster"""
    if rich:
        click.echo("🧪 Running chaos tests against production cluster with rich display...")

        config_manager = get_config()
        conn_manager = get_connection_manager(config_manager.get())
        workspace = config_manager.get_paths_config()["workspace"]

        display = create_rich_display()
        with display.live_display() as update:
            # Sync code to remote
            display.start_step("Syncing code to remote host")
            if not sync_current_state():
                display.complete_step(success=False)
                return
            display.complete_step(success=True)

            # Start production cluster and run chaos tests
            if file:
                cmd = f"""
                cd {workspace} &&
                echo "🚀 Starting production cluster..." &&
                ./scripts/setup-test-cluster.sh &&
                echo "🧪 Running chaos tests..." &&
                GUARDIAN_TEST_VM=node1 python3 -m pytest tests/{file} -v &&
                echo "🛑 Stopping production cluster..." &&
                ./scripts/stop-test-cluster.sh
                """
                step_desc = f"Running chaos tests for {file}"
            else:
                cmd = f"""
                cd {workspace} &&
                echo "🚀 Starting production cluster..." &&
                ./scripts/setup-test-cluster.sh &&
                echo "🧪 Running chaos tests..." &&
                GUARDIAN_TEST_VM=node1 python3 -m pytest tests/test_chaos.py -v &&
                echo "🛑 Stopping production cluster..." &&
                ./scripts/stop-test-cluster.sh
                """
                step_desc = "Running chaos tests"

            display.start_step(step_desc)
            try:
                display.run_command_streaming(conn_manager.execute_command_streaming(cmd), update)
                display.complete_step(success=True)
            except Exception as e:
                display.add_output(f"❌ Chaos tests failed: {e}", important=True)
                display.complete_step(success=False)
    else:
        click.echo("🧪 Running chaos tests against production cluster...")

        config_manager = get_config()
        conn_manager = get_connection_manager(config_manager.get())
        workspace = config_manager.get_paths_config()["workspace"]

        # Sync code to remote
        if not sync_current_state():
            return

        # Start production cluster and run chaos tests
        if file:
            cmd = f"""
            cd {workspace} &&
            echo "🚀 Starting production cluster..." &&
            ./scripts/setup-test-cluster.sh &&
            echo "🧪 Running chaos tests..." &&
            GUARDIAN_TEST_VM=node1 python3 -m pytest tests/{file} -v &&
            echo "🛑 Stopping production cluster..." &&
            ./scripts/stop-test-cluster.sh
            """
        else:
            cmd = f"""
            cd {workspace} &&
            echo "🚀 Starting production cluster..." &&
            ./scripts/setup-test-cluster.sh &&
            echo "🧪 Running chaos tests..." &&
            GUARDIAN_TEST_VM=node1 python3 -m pytest tests/test_chaos.py -v &&
            echo "🛑 Stopping production cluster..." &&
            ./scripts/stop-test-cluster.sh
            """

        try:
            for line in conn_manager.execute_command_streaming(cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Chaos tests failed: {e}")


# VM Management Commands
@cli.group()
def vm():
    """VM management and observability"""
    pass


@vm.command()
def list():
    """List all running Firecracker VMs (optimized)"""
    click.echo("🔍 Guardian VMs")

    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config_manager.get_paths_config()["workspace"]

    # Optimized VM status check - much faster than original
    check_cmd = f"""
    cd {workspace} 2>/dev/null || {{ echo "❌ Workspace not found"; exit 1; }}
    
    # Quick VM instance check
    if [ -d test-vm-instance ] && [ -f test-vm-instance/vm.pid ]; then
        PID=$(cat test-vm-instance/vm.pid 2>/dev/null)
        if [ -n "$PID" ] && kill -0 $PID 2>/dev/null; then
            UPTIME=$(ps -o etime= -p $PID 2>/dev/null | tr -d ' ')
            echo "test-vm-instance    🟢 Running    PID:$PID    Up:$UPTIME"
        else
            echo "test-vm-instance    🔴 Dead      PID:$PID (stale)"
        fi
    elif [ -d test-vm-instance ]; then
        echo "test-vm-instance    ⚫ Stopped    No PID file"
    else
        echo "No VM instances found"
    fi
    
    # Quick firecracker process check
    echo ""
    echo "Active Firecracker processes:"
    pgrep -f firecracker | head -5 | while read pid; do
        cmd=$(ps -p $pid -o args --no-headers 2>/dev/null | cut -c1-60)
        echo "  PID $pid: $cmd"
    done 2>/dev/null || echo "  No active Firecracker processes"
    """

    try:
        stdout, stderr = conn_manager.execute_command(check_cmd)
        click.echo(stdout)
        if stderr and "pgrep" not in stderr and "ps" not in stderr:
            click.echo(f"⚠️  {stderr}")
    except Exception as e:
        click.echo(f"❌ Failed to check VMs: {e}")


@vm.command()
@click.argument("vm_id", required=False, default="test-vm-instance")
@click.option("--follow", "-f", is_flag=True, help="Follow log output in real-time")
@click.option("--tail", "-n", default=50, help="Show last N lines")
def logs(vm_id, follow, tail):
    """Show VM logs"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config_manager.get_paths_config()["workspace"]

    if follow:
        click.echo(f"📋 Following logs for {vm_id}... (Ctrl+C to stop)")
        log_cmd = f"""
        cd {workspace}/{vm_id} 2>/dev/null || {{ echo "VM instance not found"; exit 1; }}
        if [ ! -f vm.log ]; then
            echo "Log file not found"
            exit 1
        fi
        tail -f vm.log
        """

        try:
            for line in conn_manager.execute_command_streaming(log_cmd):
                click.echo(line)
        except KeyboardInterrupt:
            click.echo("\n📋 Log following stopped")
        except Exception as e:
            click.echo(f"❌ Failed to follow logs: {e}")
    else:
        click.echo(f"📋 Last {tail} lines from {vm_id}:")
        log_cmd = f"""
        cd {workspace}/{vm_id} 2>/dev/null || {{ echo "VM instance not found"; exit 1; }}
        if [ ! -f vm.log ]; then
            echo "Log file not found"
            exit 1
        fi
        tail -{tail} vm.log
        """

        try:
            stdout, stderr = conn_manager.execute_command(log_cmd)
            click.echo(stdout)
            if stderr:
                click.echo(f"Errors: {stderr}")
        except Exception as e:
            click.echo(f"❌ Failed to get logs: {e}")


@vm.command()
@click.argument("vm_id", required=False, default="test-vm-instance")
def status(vm_id):
    """Show detailed VM status"""
    click.echo(f"🔍 {vm_id} Status")

    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config_manager.get_paths_config()["workspace"]

    status_cmd = f"""
    cd {workspace}/{vm_id} 2>/dev/null || {{ echo "❌ VM instance not found"; exit 1; }}
    
    # Process Status
    if [ -f vm.pid ]; then
        PID=$(cat vm.pid)
        if kill -0 $PID 2>/dev/null; then
            UPTIME=$(ps -o etime= -p $PID 2>/dev/null | tr -d ' ')
            MEM=$(ps -p $PID -o rss --no-headers 2>/dev/null)
            echo "Process:  🟢 Running (PID $PID, Up $UPTIME, ${{MEM}}KB)"
        else
            echo "Process:  🔴 Dead (stale PID $PID)"
        fi
    else
        echo "Process:  ⚫ Stopped (no PID file)"
    fi
    
    # SSH Status
    if timeout 3 ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p 2222 guardian@localhost "echo ok" >/dev/null 2>&1; then
        VM_UPTIME=$(ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p 2222 guardian@localhost "uptime" 2>/dev/null | cut -d',' -f1 | sed 's/.*up //')
        echo "SSH:      🟢 Ready (VM up $VM_UPTIME)"
    else
        echo "SSH:      🔴 Not accessible on port 2222"
    fi
    
    # Port Status
    if netstat -tlnp 2>/dev/null | grep :2222 >/dev/null; then
        echo "Port:     🟢 2222 listening"
    else
        echo "Port:     🔴 2222 not listening"
    fi
    
    # Log Status
    if [ -f vm.log ]; then
        LINES=$(wc -l < vm.log)
        SIZE=$(wc -c < vm.log)
        MODIFIED=$(stat -c %y vm.log | cut -d'.' -f1)
        echo "Logs:     📋 $LINES lines, $SIZE bytes (modified $MODIFIED)"
        
        echo ""
        echo "Recent log entries:"
        tail -3 vm.log | sed 's/^/  /'
    else
        echo "Logs:     ❌ No log file found"
    fi
    """

    try:
        stdout, stderr = conn_manager.execute_command(status_cmd)
        click.echo(stdout)
        if stderr and "grep" not in stderr:
            click.echo(f"⚠️  {stderr}")
    except Exception as e:
        click.echo(f"❌ Failed to get status: {e}")


@vm.command()
@click.argument("vm_id", required=False, default="test-vm-instance")
@click.option("--force", "-f", is_flag=True, help="Force kill the VM process")
def kill(vm_id, force):
    """Stop a running VM"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config_manager.get_paths_config()["workspace"]

    signal_type = "SIGKILL" if force else "SIGTERM"
    click.echo(f"🛑 Stopping {vm_id}...")

    kill_cmd = f"""
    cd {workspace}/{vm_id} 2>/dev/null || {{ echo "❌ VM instance not found"; exit 1; }}
    
    if [ ! -f vm.pid ]; then
        echo "❌ No PID file found"
        exit 1
    fi
    
    PID=$(cat vm.pid)
    if ! kill -0 $PID 2>/dev/null; then
        echo "⚠️  Process $PID not running (cleaning up stale PID file)"
        rm -f vm.pid
        exit 0
    fi
    
    if [ "{force}" = "True" ]; then
        kill -9 $PID
        echo "🔴 Sent SIGKILL to PID $PID"
    else
        kill -15 $PID
        echo "🟡 Sent SIGTERM to PID $PID, waiting..."
        for i in {{1..5}}; do
            if ! kill -0 $PID 2>/dev/null; then
                echo "✅ Process stopped gracefully"
                break
            fi
            sleep 1
        done
        
        if kill -0 $PID 2>/dev/null; then
            echo "🔴 Force killing stubborn process..."
            kill -9 $PID
        fi
    fi
    
    rm -f vm.pid
    echo "✅ VM stopped and cleaned up"
    """

    try:
        stdout, stderr = conn_manager.execute_command(kill_cmd)
        click.echo(stdout)
        if stderr and "kill" not in stderr:
            click.echo(f"⚠️  {stderr}")
    except Exception as e:
        click.echo(f"❌ Failed to stop VM: {e}")


@vm.command()
def cleanup():
    """Clean up old/zombie Firecracker processes"""
    click.echo("🧹 Cleaning up old Firecracker processes...")

    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)

    cleanup_cmd = """
    echo "Finding old Firecracker processes..."
    
    # Kill old firecracker processes (older than 1 hour)
    OLD_PROCS=$(ps -eo pid,etime,cmd | grep firecracker | grep -v grep | awk '$2 ~ /^[0-9][0-9]:[0-9][0-9]:[0-9][0-9]/ || $2 ~ /^[0-9]+-/ {print $1}')
    
    if [ -n "$OLD_PROCS" ]; then
        echo "Killing old processes: $OLD_PROCS"
        echo "$OLD_PROCS" | xargs kill -9 2>/dev/null || true
        echo "✅ Cleaned up old processes"
    else
        echo "✅ No old processes found"
    fi
    
    # Clean up temporary directories
    echo "Cleaning temporary directories..."
    find /tmp -name "tdx-test-*" -type d -mtime +1 -exec rm -rf {} + 2>/dev/null || true
    find /tmp -name "firecracker-*.socket" -mtime +1 -delete 2>/dev/null || true
    
    echo "✅ Cleanup complete"
    """

    try:
        stdout, stderr = conn_manager.execute_command(cleanup_cmd)
        click.echo(stdout)
        if stderr and "find" not in stderr:
            click.echo(f"⚠️  {stderr}")
    except Exception as e:
        click.echo(f"❌ Failed to cleanup: {e}")


@network.command()
def diagnose():
    """Comprehensive host network diagnostics"""

    click.echo("🔍 Host Network Diagnostics")
    click.echo("=" * 50)

    def check_cmd(cmd, success_msg, fail_msg):
        """Run command and return success status"""
        result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        if result.returncode == 0:
            click.echo(f"✅ {success_msg}")
            return True, result.stdout.strip()
        else:
            click.echo(f"❌ {fail_msg}")
            return False, result.stderr.strip()

    # 1. System Environment
    click.echo("\n📋 System Environment:")

    # Check if running in container
    if os.path.exists("/.dockerenv"):
        click.echo("⚠️  Running in Docker container")
    elif os.path.exists("/proc/vz"):
        click.echo("⚠️  Running in OpenVZ container")
    else:
        click.echo("✅ Running on bare metal/VM")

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

    # Check device node
    if os.path.exists("/dev/net/tun"):
        click.echo("✅ /dev/net/tun device exists")
        # Check permissions
        stat_info = os.stat("/dev/net/tun")
        mode = oct(stat_info.st_mode)[-3:]
        click.echo(f"   Permissions: {mode}")
    else:
        click.echo("❌ /dev/net/tun device missing")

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

    result = subprocess.run(["ip", "link", "show", TAP_NAME], capture_output=True, text=True)
    if result.returncode == 0:
        if "state UP" in result.stdout:
            click.echo(f"✅ {TAP_NAME} exists and is UP")
        else:
            click.echo(f"⚠️  {TAP_NAME} exists but is DOWN")

        # Show IP configuration
        result = subprocess.run(["ip", "addr", "show", TAP_NAME], capture_output=True, text=True)
        if TAP_IP in result.stdout:
            click.echo(f"✅ {TAP_NAME} has correct IP {TAP_IP}")
        else:
            click.echo(f"❌ {TAP_NAME} missing IP {TAP_IP}")
    else:
        click.echo(f"❌ {TAP_NAME} interface not found")

    # 5. Capabilities and Security
    click.echo("\n🔒 Security Context:")

    # Check if running as root
    if os.geteuid() == 0:
        click.echo("✅ Running as root")
    else:
        click.echo("⚠️  Not running as root")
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
        subprocess.run(f"sudo ip link delete {test_tap}", shell=True, capture_output=True)
        click.echo(f"✅ TAP creation/deletion works")

    click.echo("\n" + "=" * 50)
    click.echo("💡 If issues persist, check:")
    click.echo("   - Kernel modules: modprobe tun")
    click.echo("   - Permissions: sudo access")
    click.echo("   - Container limits: --cap-add=NET_ADMIN")
    click.echo("   - SELinux policies: setsebool -P container_use_devices=true")
    click.echo("   - Install nftables: sudo apt install nftables")
    click.echo("   - Clean legacy rules: guardian network cleanup")


if __name__ == "__main__":
    cli()
