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
    """Minimal, reliable network setup for Firecracker VMs"""

    def run_cmd(cmd, description):
        """Run command with simple error handling"""
        result = subprocess.run(f"sudo {cmd}", shell=True, capture_output=True, text=True)
        if result.returncode != 0:
            click.echo(f"❌ {description} failed: {result.stderr.strip()}")
            return False
        click.echo(f"✅ {description}")
        return True

    click.echo("🌐 Setting up Firecracker networking...")

    # 1. Ensure TUN module is loaded
    if not run_cmd("modprobe tun", "Load TUN module"):
        return False

    # 2. Create TAP device (delete first if exists)
    run_cmd(f"ip link delete {TAP_NAME}", "Clean existing TAP device")  # Ignore errors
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

    # 6. Setup NAT (remove existing rules first)
    run_cmd(f"iptables -t nat -D POSTROUTING -s {GUEST_IP}/32 -o {main_iface} -j MASQUERADE", "Remove old NAT rule")
    run_cmd(f"iptables -D FORWARD -i {TAP_NAME} -o {main_iface} -j ACCEPT", "Remove old forward rule")
    run_cmd(
        f"iptables -D FORWARD -i {main_iface} -o {TAP_NAME} -m state --state RELATED,ESTABLISHED -j ACCEPT",
        "Remove old return rule",
    )

    # Add new rules
    if not run_cmd(f"iptables -t nat -A POSTROUTING -s {GUEST_IP}/32 -o {main_iface} -j MASQUERADE", "Setup NAT"):
        return False
    if not run_cmd(f"iptables -A FORWARD -i {TAP_NAME} -o {main_iface} -j ACCEPT", "Setup forward rule"):
        return False
    if not run_cmd(
        f"iptables -A FORWARD -i {main_iface} -o {TAP_NAME} -m state --state RELATED,ESTABLISHED -j ACCEPT",
        "Setup return rule",
    ):
        return False

    # 7. Simple validation
    time.sleep(1)  # Let interface settle
    result = subprocess.run(["ip", "addr", "show", TAP_NAME], capture_output=True, text=True)
    if result.returncode != 0 or TAP_IP not in result.stdout or "state UP" not in result.stdout:
        click.echo("❌ TAP interface validation failed")
        return False

    click.echo("🎉 Network setup completed successfully!")
    return True


@network.command()
def cleanup():
    """Clean network configuration"""

    def run_cmd(cmd):
        subprocess.run(f"sudo {cmd}", shell=True, capture_output=True)

    click.echo("🧹 Cleaning up network configuration...")

    # Remove iptables rules (ignore errors)
    run_cmd("iptables -t nat -D POSTROUTING -s 172.16.0.2/32 -j MASQUERADE")
    run_cmd("iptables -D FORWARD -i tap0 -j ACCEPT")
    run_cmd("iptables -D FORWARD -o tap0 -m state --state RELATED,ESTABLISHED -j ACCEPT")

    # Remove TAP device
    run_cmd(f"ip link delete {TAP_NAME}")

    click.echo("✅ Network cleanup completed")


def verify_network_ready():
    """Simple network readiness check"""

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

    click.echo("✅ Network ready")
    return True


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
        ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no guardian@172.16.0.2 "{cmd_str}"
        """

        try:
            for line in conn_manager.execute_command_streaming(ssh_cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Command failed: {e}")
    else:
        # Interactive SSH session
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
    ssh -o StrictHostKeyChecking=no guardian@172.16.0.2 "cd /workspace && cargo test --workspace"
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

    # 6. Functional Test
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


if __name__ == "__main__":
    cli()
