"""Main CLI interface for Guardian"""

import click
import subprocess
import tempfile
import os
import time
from .setup import GuardianSetup
from .config import GuardianConfig
from .connection_manager import get_connection_manager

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
    config_manager = GuardianConfig()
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


def setup_host_networking():
    """Setup host networking for TDX VMs - robust implementation based on setup-network.sh"""
    click.echo("🌐 Setting up host networking for TDX VMs...")

    def run_with_sudo(cmd):
        """Run command with sudo, handling both list and string formats"""
        if isinstance(cmd, str):
            return subprocess.run(f"sudo {cmd}", shell=True, capture_output=True, text=True)
        else:
            return subprocess.run(["sudo"] + cmd, capture_output=True, text=True)

    def check_success(description, result):
        """Check if command succeeded and print appropriate message"""
        if result.returncode == 0:
            click.echo(f"✅ {description}")
            return True
        else:
            click.echo(f"❌ {description} failed: {result.stderr.strip()}")
            return False

    try:
        # 1. Load TUN module if not loaded
        click.echo("\n🔧 Loading TUN module...")
        result = subprocess.run(["lsmod"], capture_output=True, text=True)
        if "tun" not in result.stdout:
            result = run_with_sudo("modprobe tun")
            if not check_success("TUN module loaded", result):
                return False
        else:
            click.echo("✅ TUN module already loaded")

        # 2. Create /dev/net/tun if missing
        click.echo("\n🔧 Checking TUN device node...")
        if not os.path.exists("/dev/net/tun"):
            result = run_with_sudo("mkdir -p /dev/net")
            if result.returncode == 0:
                result = run_with_sudo("mknod /dev/net/tun c 10 200")
                if result.returncode == 0:
                    result = run_with_sudo("chmod 666 /dev/net/tun")
                    if not check_success("TUN device node created", result):
                        return False
                else:
                    click.echo(f"❌ Failed to create TUN device node: {result.stderr.strip()}")
                    return False
            else:
                click.echo(f"❌ Failed to create /dev/net directory: {result.stderr.strip()}")
                return False
        else:
            click.echo("✅ TUN device node exists")

        # 3. Create TAP device if it doesn't exist
        click.echo("\n🔧 Setting up TAP device...")
        result = subprocess.run(["ip", "link", "show", TAP_NAME], capture_output=True, text=True)
        if result.returncode != 0:
            result = run_with_sudo(f"ip tuntap add {TAP_NAME} mode tap")
            if not check_success(f"TAP device {TAP_NAME} created", result):
                return False
        else:
            click.echo(f"✅ TAP device {TAP_NAME} already exists")

        # 4. Configure TAP device IP
        click.echo("\n🔧 Configuring TAP device IP...")
        result = subprocess.run(["ip", "addr", "show", TAP_NAME], capture_output=True, text=True)
        if TAP_IP not in result.stdout:
            result = run_with_sudo(f"ip addr add {TAP_IP}{SUBNET_MASK} dev {TAP_NAME}")
            if not check_success("TAP device IP configured", result):
                return False
        else:
            click.echo("✅ TAP device IP already configured")

        # 5. Bring up TAP device with robust retry logic
        click.echo("\n🔧 Bringing up TAP device...")
        result = subprocess.run(["ip", "link", "show", TAP_NAME], capture_output=True, text=True)
        if "state UP" not in result.stdout:
            # Try to bring up the device with multiple attempts
            max_attempts = 5
            for attempt in range(1, max_attempts + 1):
                result = run_with_sudo(f"ip link set {TAP_NAME} up")
                if result.returncode == 0:
                    # Wait for device state to settle
                    time.sleep(1.0)

                    # Verify device is actually UP
                    result = subprocess.run(["ip", "link", "show", TAP_NAME], capture_output=True, text=True)
                    if "state UP" in result.stdout:
                        click.echo(f"✅ TAP device brought up (attempt {attempt})")
                        break
                    elif attempt < max_attempts:
                        click.echo(f"⚠️  TAP device not UP after attempt {attempt}, retrying...")
                        time.sleep(2.0)  # Longer delay between attempts
                    else:
                        click.echo("❌ TAP device failed to come up after all attempts")
                        click.echo(f"   Last status: {result.stdout.strip()}")
                        return False
                else:
                    click.echo(f"❌ Failed to bring up TAP device (attempt {attempt}): {result.stderr.strip()}")
                    if attempt == max_attempts:
                        return False
                    time.sleep(2.0)
        else:
            click.echo("✅ TAP device already up")

        # 6. Enable IP forwarding
        click.echo("\n🔧 Enabling IP forwarding...")
        try:
            with open("/proc/sys/net/ipv4/ip_forward", "r") as f:
                if f.read().strip() != "1":
                    result = run_with_sudo("sh -c 'echo 1 > /proc/sys/net/ipv4/ip_forward'")
                    if not check_success("IP forwarding enabled", result):
                        return False
                else:
                    click.echo("✅ IP forwarding already enabled")
        except Exception as e:
            click.echo(f"❌ Could not check/set IP forwarding: {e}")
            return False

        # 7. Detect main network interface with better logic
        click.echo("\n🔧 Detecting main network interface...")
        result = subprocess.run(["ip", "route"], capture_output=True, text=True)
        main_iface = None

        # Parse default route more carefully
        for line in result.stdout.split("\n"):
            if "default" in line:
                parts = line.split()
                for i, part in enumerate(parts):
                    if part == "dev" and i + 1 < len(parts):
                        main_iface = parts[i + 1]
                        break
                if main_iface:
                    break

        # Fallback to common interface names
        if not main_iface:
            click.echo("⚠️  Could not detect main interface from routing table, trying common names...")
            for iface in ["eth0", "ens3", "enp0s3", "wlan0", "wlp0s20f3"]:
                result = subprocess.run(["ip", "link", "show", iface], capture_output=True, text=True)
                if result.returncode == 0 and "state UP" in result.stdout:
                    main_iface = iface
                    break

        if not main_iface:
            click.echo("❌ Could not detect main network interface")
            click.echo("   Please check your network configuration")
            return False

        click.echo(f"✅ Main interface detected: {main_iface}")

        # 8. Set up NAT rules with better error handling
        click.echo("\n🔧 Setting up NAT rules...")

        # Masquerade rule
        result = run_with_sudo(f"iptables -t nat -C POSTROUTING -o {main_iface} -s {GUEST_IP} -j MASQUERADE")
        if result.returncode != 0:
            result = run_with_sudo(f"iptables -t nat -A POSTROUTING -o {main_iface} -s {GUEST_IP} -j MASQUERADE")
            if not check_success("Masquerade rule added", result):
                return False
        else:
            click.echo("✅ Masquerade rule already exists")

        # Connection tracking rule
        result = run_with_sudo("iptables -C FORWARD -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT")
        if result.returncode != 0:
            result = run_with_sudo("iptables -A FORWARD -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT")
            if not check_success("Connection tracking rule added", result):
                return False
        else:
            click.echo("✅ Connection tracking rule already exists")

        # Forward rule
        result = run_with_sudo(f"iptables -C FORWARD -i {TAP_NAME} -o {main_iface} -j ACCEPT")
        if result.returncode != 0:
            result = run_with_sudo(f"iptables -A FORWARD -i {TAP_NAME} -o {main_iface} -j ACCEPT")
            if not check_success("Forward rule added", result):
                return False
        else:
            click.echo("✅ Forward rule already exists")

        # 9. Set up SSH port forwarding
        click.echo("\n🔧 Setting up SSH port forwarding...")
        result = run_with_sudo(
            f"iptables -t nat -C PREROUTING -p tcp --dport {SSH_PORT} -j DNAT --to-destination {GUEST_IP}:22"
        )
        if result.returncode != 0:
            result = run_with_sudo(
                f"iptables -t nat -A PREROUTING -p tcp --dport {SSH_PORT} -j DNAT --to-destination {GUEST_IP}:22"
            )
            if not check_success("SSH port forwarding rule added", result):
                return False
        else:
            click.echo("✅ SSH port forwarding rule already exists")

        # 10. Verify network setup
        click.echo("\n🔍 Verifying network setup...")

        # Verify TAP device status
        result = subprocess.run(["ip", "addr", "show", TAP_NAME], capture_output=True, text=True)
        if result.returncode == 0 and "state UP" in result.stdout and TAP_IP in result.stdout:
            click.echo(f"✅ TAP device {TAP_NAME} is UP with correct IP")
        else:
            click.echo(f"❌ TAP device verification failed")
            return False

        # Verify iptables rules
        result = run_with_sudo("iptables -t nat -L POSTROUTING -n")
        if result.returncode == 0 and GUEST_IP in result.stdout:
            click.echo("✅ NAT rules verified")
        else:
            click.echo("❌ NAT rules verification failed")

        result = run_with_sudo("iptables -L FORWARD -n")
        if result.returncode == 0 and TAP_NAME in result.stdout:
            click.echo("✅ Forward rules verified")
        else:
            click.echo("❌ Forward rules verification failed")

        click.echo("\n🎉 Host networking setup complete!")
        click.echo("=" * 50)
        click.echo(f"🌐 TAP device: {TAP_NAME} ({TAP_IP}{SUBNET_MASK})")
        click.echo(f"🌐 Guest IP: {GUEST_IP}")
        click.echo(f"🌐 Main interface: {main_iface}")
        click.echo(f"🔑 SSH port: {SSH_PORT}")

        return True

    except subprocess.CalledProcessError as e:
        click.echo(f"❌ Network setup failed: {e}")
        return False
    except Exception as e:
        click.echo(f"❌ Unexpected error during network setup: {e}")
        return False


@network.command()
def cleanup():
    """Clean up network configuration"""
    click.echo("🧹 Cleaning up network configuration...")

    try:
        # Remove iptables rules
        subprocess.run(
            ["sudo", "iptables", "-t", "nat", "-D", "POSTROUTING", "-s", GUEST_IP, "-j", "MASQUERADE"],
            capture_output=True,
        )
        subprocess.run(
            [
                "sudo",
                "iptables",
                "-t",
                "nat",
                "-D",
                "PREROUTING",
                "-p",
                "tcp",
                "--dport",
                SSH_PORT,
                "-j",
                "DNAT",
                "--to-destination",
                f"{GUEST_IP}:22",
            ],
            capture_output=True,
        )
        subprocess.run(
            ["sudo", "iptables", "-D", "FORWARD", "-i", TAP_NAME, "-j", "ACCEPT"],
            capture_output=True,
        )
        click.echo("✅ iptables rules removed")

        # Remove TAP device
        subprocess.run(["sudo", "ip", "link", "delete", TAP_NAME], capture_output=True)
        click.echo(f"✅ TAP device {TAP_NAME} removed")

        click.echo("🎉 Network cleanup completed!")

    except Exception as e:
        click.echo(f"❌ Network cleanup failed: {e}")


def verify_network_ready():
    """Verify network is ready for VM launch"""
    try:
        # Check TAP device exists and is up
        result = subprocess.run(["ip", "link", "show", TAP_NAME], capture_output=True, text=True)
        if result.returncode != 0:
            click.echo(f"❌ TAP device {TAP_NAME} not found")
            return False

        if "state UP" not in result.stdout:
            click.echo(f"❌ TAP device {TAP_NAME} is not up")
            return False

        # Check TAP device has correct IP
        result = subprocess.run(["ip", "addr", "show", TAP_NAME], capture_output=True, text=True)
        if TAP_IP not in result.stdout:
            click.echo(f"❌ TAP device {TAP_NAME} missing IP {TAP_IP}")
            return False

        # Check IP forwarding is enabled
        with open("/proc/sys/net/ipv4/ip_forward", "r") as f:
            if f.read().strip() != "1":
                click.echo("❌ IP forwarding not enabled")
                return False

        # Check basic iptables rules exist
        result = subprocess.run(
            ["sudo", "iptables", "-t", "nat", "-L", "POSTROUTING", "-n"], capture_output=True, text=True
        )
        if GUEST_IP not in result.stdout:
            click.echo("❌ NAT rules not configured")
            return False

        click.echo("✅ Network ready for VM launch")
        return True

    except Exception as e:
        click.echo(f"❌ Network verification failed: {e}")
        return False


def sync_and_ensure_test_vm():
    """Sync code and ensure test VM is running with simplified Nix-only approach"""
    config_manager = GuardianConfig()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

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
    
    # Copy files from nix result (resolve symlinks) and set proper permissions
    echo "📁 Setting up VM files..."
    rm -f vmlinux rootfs.img launch-firecracker-vm.sh 2>/dev/null || true &&
    
    # Copy and verify each file individually
    if [ -f ../test-vm/vmlinux ]; then
        cp -L ../test-vm/vmlinux . && echo "✅ Copied vmlinux (kernel only)"
    else
        echo "❌ vmlinux not found in ../test-vm/"
        exit 1
    fi &&
    
    if [ -f ../test-vm/rootfs.img ]; then
        cp -L ../test-vm/rootfs.img . && echo "✅ Copied rootfs.img (separate rootfs)"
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
    
    # Set proper permissions for Firecracker (must be readable by firecracker process)
    echo "🔧 Setting file permissions..."
    chmod 644 vmlinux rootfs.img &&
    chmod +x launch-firecracker-vm.sh &&
    
    # Verify permissions and ownership
    echo "📋 File permissions:"
    ls -la vmlinux rootfs.img launch-firecracker-vm.sh &&
    
    # Kill existing VM if running (force restart for updates)
    if [ -f vm.pid ] && kill -0 $(cat vm.pid) 2>/dev/null; then
        echo "🔄 Stopping existing VM for restart..."
        kill $(cat vm.pid) || true
        sleep 2
        kill -9 $(cat vm.pid) 2>/dev/null || true
        rm -f vm.pid
    fi &&
    
    # Verify kernel format (follow symlinks)
    echo "🔍 Verifying kernel format..."
    if file -L vmlinux | grep -q "ELF.*executable"; then
        echo "✅ Kernel is in ELF format"
    else
        echo "❌ Kernel is not in ELF format:"
        file -L vmlinux
        exit 1
    fi &&
    
    # Start TDX VM with Firecracker
    echo "🔥 Starting TDX test VM with Firecracker..."
    ./launch-firecracker-vm.sh > vm.log 2>&1 &
    VM_PID=$!
    echo $VM_PID > vm.pid
    echo "Firecracker VM started with PID $VM_PID"
    
    # Wait for SSH to be ready with better error reporting
    echo "⏳ Waiting for VM to boot and SSH to be ready..."
    for i in {{1..30}}; do
        if ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p 2222 guardian@localhost "echo 'TDX VM Ready'" 2>/dev/null; then
            echo "✅ TDX test VM ready (attempt $i)"
            break
        fi
        if [ $i -eq 30 ]; then
            echo "❌ VM failed to start or SSH not accessible after 2.5 minutes"
            echo "🔍 Checking VM process..."
            if [ -f vm.pid ] && kill -0 $(cat vm.pid) 2>/dev/null; then
                echo "VM process is running (PID: $(cat vm.pid)), but SSH not responding"
                echo "Last 30 lines of VM log:"
                tail -30 vm.log
            else
                echo "VM process not running"
                echo "Full VM log:"
                cat vm.log
            fi
            echo ""
            echo "🔧 Troubleshooting tips:"
            echo "  - Check 'guardian vm logs' for detailed boot messages"
            echo "  - Check 'guardian vm status' for process and network status"
            echo "  - Verify TDX hardware support on host system"
            exit 1
        fi
        if [ $((i % 5)) -eq 0 ]; then
            echo "Attempt $i/30: Still waiting for SSH..."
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
        -e "ssh -o StrictHostKeyChecking=no -p 2222" \
        {workspace}/ guardian@localhost:/workspace/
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
def ssh(command):
    """SSH into test VM for debugging"""
    config_manager = GuardianConfig()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    # Ensure test VM is running and synced
    if not sync_and_ensure_test_vm():
        return

    if command:
        # Execute single command
        cmd_str = " ".join(command)
        ssh_cmd = f"""
        cd {workspace}/test-vm-instance &&
        ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no -p 2222 guardian@localhost "{cmd_str}"
        """

        try:
            for line in conn_manager.execute_command_streaming(ssh_cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Command failed: {e}")
    else:
        # Interactive SSH session
        ssh_cmd = f"ssh -o StrictHostKeyChecking=no -p 2222 guardian@localhost"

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
    """Send current git state to remote (including uncommitted changes)"""
    config_manager = GuardianConfig()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False

    config = config_manager.get()
    remote = config["remote"]
    workspace = config["paths"]["workspace"]
    conn_manager = get_connection_manager(config)

    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            bundle_path = os.path.join(temp_dir, "current.bundle")

            # Check if we're in a git repository
            result = subprocess.run(["git", "rev-parse", "--git-dir"], capture_output=True, text=True)
            if result.returncode != 0:
                click.echo("❌ Not in a git repository")
                return False

            # Check if there are any changes to stage
            status_result = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True)
            has_changes = bool(status_result.stdout.strip())

            if has_changes:
                # Stage all changes temporarily to include uncommitted changes
                subprocess.run(["git", "add", "."], check=True)

                # Create a temporary commit with staged changes
                subprocess.run(["git", "commit", "-m", "temp commit for sync"], check=True)

                # Create bundle with current state (including uncommitted changes)
                result = subprocess.run(
                    ["git", "bundle", "create", bundle_path, "HEAD"], capture_output=True, text=True
                )

                # Reset to previous state (remove the temporary commit)
                subprocess.run(["git", "reset", "HEAD~1"], check=True)
            else:
                # No uncommitted changes, just create bundle from HEAD
                result = subprocess.run(
                    ["git", "bundle", "create", bundle_path, "HEAD"], capture_output=True, text=True
                )

            if result.returncode != 0:
                click.echo(f"❌ Failed to create git bundle: {result.stderr}")
                return False

            # Transfer bundle to remote
            scp_cmd = [
                "scp",
                "-i",
                remote["ssh_key"],
                bundle_path,
                f"{remote['username']}@{remote['host']}:/tmp/current.bundle",
            ]

            result = subprocess.run(scp_cmd, capture_output=True, text=True)
            if result.returncode != 0:
                click.echo(f"❌ Failed to transfer bundle: {result.stderr}")
                return False

            # Initialize workspace if it doesn't exist
            init_cmd = f"""
            if [ ! -d {workspace}/.git ]; then
                mkdir -p {workspace}
                cd {workspace}
                git init 2>/dev/null
                git config user.email "guardian@localhost"
                git config user.name "Guardian CLI"
            fi
            """

            stdout, stderr = conn_manager.execute_command(init_cmd)
            if stderr and "already exists" not in stderr and "error" in stderr.lower():
                click.echo(f"❌ Failed to initialize workspace: {stderr}")
                return False

            # Extract bundle and update workspace
            update_cmd = f"""
            cd {workspace} &&
            git fetch /tmp/current.bundle HEAD:temp-master &&
            git checkout temp-master &&
            git branch -D master 2>/dev/null || true &&
            git checkout -b master &&
            git branch -D temp-master &&
            rm /tmp/current.bundle
            """

            stdout, stderr = conn_manager.execute_command(update_cmd)
            if stderr and "error" in stderr.lower():
                click.echo(f"❌ Failed to update workspace: {stderr}")
                return False

            # VM files will be built on remote, no need to copy
            return True

    except subprocess.CalledProcessError as e:
        click.echo(f"❌ Git operation failed: {e}")
        return False
    except Exception as e:
        click.echo(f"❌ Sync failed: {e}")
        return False


@test.command()
def unit():
    """Run Rust unit tests in TDX test VM"""
    click.echo("🧪 Running unit tests in TDX test VM (firecracker)...")

    # Ensure test VM is running and synced
    if not sync_and_ensure_test_vm():
        return

    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    # Run tests in TDX test VM
    test_cmd = f"""
    cd {workspace}/test-vm-instance &&
    ssh -o StrictHostKeyChecking=no -p 2222 guardian@localhost "cd /workspace && cargo test --workspace"
    """

    try:
        for line in conn_manager.execute_command_streaming(test_cmd):
            click.echo(line)
    except Exception as e:
        click.echo(f"❌ Unit tests failed: {e}")


@test.command()
@click.option("--file", help="Specific test file to run")
def integration(file):
    """Run Python integration tests against production cluster"""
    click.echo("🧪 Running integration tests against production cluster...")

    config_manager = GuardianConfig()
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
def chaos(file):
    """Run chaos tests against production cluster"""
    click.echo("🧪 Running chaos tests against production cluster...")

    config_manager = GuardianConfig()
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
    """List all running Firecracker VMs"""
    click.echo("🔍 Guardian VMs")

    config_manager = GuardianConfig()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config_manager.get_paths_config()["workspace"]

    # Check for current test VM instance only
    check_cmd = f"""
    cd {workspace} 2>/dev/null || {{ echo "❌ Workspace not found"; exit 1; }}
    
    if [ -d test-vm-instance ]; then
        cd test-vm-instance
        
        # Check VM status
        if [ -f vm.pid ]; then
            PID=$(cat vm.pid)
            if kill -0 $PID 2>/dev/null; then
                STATUS="🟢 Running"
                UPTIME=$(ps -o etime= -p $PID 2>/dev/null | tr -d ' ' || echo 'Unknown')
                
                # Check SSH connectivity
                if timeout 3 ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p 2222 guardian@localhost "echo ok" >/dev/null 2>&1; then
                    SSH_STATUS="🟢 SSH Ready"
                else
                    SSH_STATUS="🔴 SSH Down"
                fi
                
                # Get log info
                if [ -f vm.log ]; then
                    LOG_LINES=$(wc -l < vm.log)
                    LOG_STATUS="📋 $LOG_LINES lines"
                else
                    LOG_STATUS="❌ No logs"
                fi
                
                echo "test-vm-instance    $STATUS    PID:$PID    Up:$UPTIME    $SSH_STATUS    $LOG_STATUS"
            else
                echo "test-vm-instance    🔴 Dead      PID:$PID (stale)    ❌ SSH Down    📋 Check logs"
            fi
        else
            echo "test-vm-instance    ⚫ Stopped    No PID file         ❌ SSH Down    📋 No logs"
        fi
    else
        echo "No VM instances found"
    fi
    
    # Show active firecracker processes (clean)
    echo ""
    echo "Active Firecracker processes:"
    ps aux | grep -E 'firecracker.*api-sock|firecracker.*config-file' | grep -v grep | while read line; do
        PID=$(echo "$line" | awk '{{print $2}}')
        CMD=$(echo "$line" | awk '{{for(i=11;i<=NF;i++) printf "%s ", $i; print ""}}' | cut -c1-60)
        echo "  PID $PID: $CMD"
    done || echo "  No active Firecracker processes"
    """

    try:
        stdout, stderr = conn_manager.execute_command(check_cmd)
        click.echo(stdout)
        if stderr and "grep" not in stderr:
            click.echo(f"⚠️  {stderr}")
    except Exception as e:
        click.echo(f"❌ Failed to check VMs: {e}")


@vm.command()
@click.argument("vm_id", required=False, default="test-vm-instance")
@click.option("--follow", "-f", is_flag=True, help="Follow log output in real-time")
@click.option("--tail", "-n", default=50, help="Show last N lines")
def logs(vm_id, follow, tail):
    """Show VM logs"""
    config_manager = GuardianConfig()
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

    config_manager = GuardianConfig()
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
    config_manager = GuardianConfig()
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

    config_manager = GuardianConfig()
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
    """Run network diagnostics"""
    click.echo("🔍 Running network diagnostics...")

    # Check TUN functionality (improved detection)
    if os.path.exists("/dev/net/tun"):
        result = subprocess.run(["test", "-c", "/dev/net/tun"], capture_output=True)
        if result.returncode == 0:
            click.echo("✅ TUN functionality available")
        else:
            click.echo("❌ TUN device node not functional")
    else:
        click.echo("❌ /dev/net/tun missing")

    # Check if TUN module is loaded (fallback check)
    result = subprocess.run(["lsmod"], capture_output=True, text=True)
    if "tun" in result.stdout:
        click.echo("✅ TUN module explicitly loaded")
    else:
        click.echo("ℹ️  TUN module not in lsmod (may be built-in)")

    # Check TAP device with detailed status
    result = subprocess.run(["ip", "link", "show", TAP_NAME], capture_output=True, text=True)
    if result.returncode == 0:
        click.echo(f"✅ TAP device {TAP_NAME} exists")
        if "state UP" in result.stdout:
            click.echo(f"✅ TAP device {TAP_NAME} is UP")
        elif "state DOWN" in result.stdout:
            click.echo(f"❌ TAP device {TAP_NAME} is DOWN")
        else:
            click.echo(f"⚠️  TAP device {TAP_NAME} state unclear")
            click.echo(f"   Status: {result.stdout.strip()}")
    else:
        click.echo(f"❌ TAP device {TAP_NAME} not found")

    # Check TAP IP configuration
    if result.returncode == 0:
        result = subprocess.run(["ip", "addr", "show", TAP_NAME], capture_output=True, text=True)
        if TAP_IP in result.stdout:
            click.echo(f"✅ TAP device has correct IP ({TAP_IP}{SUBNET_MASK})")
        else:
            click.echo(f"❌ TAP device missing IP configuration")

    # Check IP forwarding
    try:
        with open("/proc/sys/net/ipv4/ip_forward", "r") as f:
            value = f.read().strip()
            if value == "1":
                click.echo("✅ IP forwarding enabled")
            else:
                click.echo(f"❌ IP forwarding disabled (value: {value})")
    except Exception as e:
        click.echo(f"❌ Could not check IP forwarding: {e}")

    # Check iptables rules with detailed output
    try:
        result = subprocess.run(
            ["sudo", "iptables", "-t", "nat", "-L", "POSTROUTING", "-n"], capture_output=True, text=True
        )
        if result.returncode == 0 and GUEST_IP in result.stdout:
            click.echo("✅ NAT masquerade rules configured")
        else:
            click.echo("❌ NAT masquerade rules missing")

        result = subprocess.run(
            ["sudo", "iptables", "-t", "nat", "-L", "PREROUTING", "-n"], capture_output=True, text=True
        )
        if result.returncode == 0 and SSH_PORT in result.stdout:
            click.echo("✅ SSH port forwarding configured")
        else:
            click.echo("❌ SSH port forwarding missing")

        result = subprocess.run(["sudo", "iptables", "-L", "FORWARD", "-n"], capture_output=True, text=True)
        if result.returncode == 0 and TAP_NAME in result.stdout:
            click.echo("✅ Forward rules configured")
        else:
            click.echo("❌ Forward rules missing")

    except Exception as e:
        click.echo(f"❌ Could not check iptables rules: {e}")

    # Check main network interface
    result = subprocess.run(["ip", "route"], capture_output=True, text=True)
    main_iface = None
    for line in result.stdout.split("\n"):
        if "default" in line:
            parts = line.split()
            if len(parts) >= 5:
                main_iface = parts[4]
                break

    if main_iface:
        click.echo(f"✅ Main network interface detected: {main_iface}")
    else:
        click.echo("❌ Could not detect main network interface")


if __name__ == "__main__":
    cli()
