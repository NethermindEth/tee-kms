"""VM management commands for Guardian CLI"""

import click
import subprocess
import tempfile
import os
import time
from .config import get_config
from .connection_manager import get_connection_manager
from .rich_display import create_rich_display
from .network import verify_network_ready, setup_host_networking

# Test VM constants
TEST_VM_NAME = "test-vm"
TEST_VM_IP = "192.168.100.50"


@click.group()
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


def sync_current_state():
    """Sync current git state to remote host"""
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


def sync_and_ensure_test_vm():
    """Sync code and ensure test VM is running with simplified Nix-only approach"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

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
            for line in conn_manager.execute_command_streaming(build_cmd):
                display.add_output(line)
                update()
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
            for line in conn_manager.execute_command_streaming(setup_cmd):
                display.add_output(line)
                update()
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
