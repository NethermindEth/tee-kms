"""VM management commands for Guardian CLI"""

import click
import subprocess
import tempfile
import os
import time
import json
from .config import get_config
from .connection_manager import get_connection_manager
from .textual_display import launch_tui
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
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config_manager.get_paths_config()["workspace"]

    # Print header
    click.echo("VM NAME                 STATUS       DETAILS")
    click.echo("─" * 60)

    # Optimized VM status check - much faster than original
    check_cmd = f"""
    cd {workspace}
    if [ -d test-vm-instance ] && [ -f test-vm-instance/vm.pid ]; then
        PID=$(cat test-vm-instance/vm.pid 2>/dev/null)
        if [ -n "$PID" ] && kill -0 $PID 2>/dev/null; then
            UPTIME=$(ps -o etime= -p $PID 2>/dev/null | tr -d ' ')
            
            # Get tap interface IP
            TAP_IP=$(ip addr show tap0 2>/dev/null | grep 'inet ' | awk '{{print $2}}' | cut -d'/' -f1 || echo "N/A")
            
            # VM is configured with 2GB RAM, 2 vCPUs, tap0 interface (from launch script)
            echo "test-vm-instance        🟢 Running   PID:$PID Up:$UPTIME 2GB/2vCPU tap0:$TAP_IP"
        else
            echo "test-vm-instance        🔴 Dead      PID:$PID (stale)"
        fi
    elif [ -d test-vm-instance ]; then
        echo "test-vm-instance        ⚫ Stopped    No PID file"
    else
        echo "No VM instances found"
    fi
    """

    try:
        stdout, stderr = conn_manager.execute_command(check_cmd)
        click.echo(stdout)
        if stderr and "pgrep" not in stderr and "ps" not in stderr:
            click.echo(f"⚠️  {stderr}")
    except Exception as e:
        click.echo(f"❌ Failed to check VM status: {e}")
        return


def _run_subprocess_streaming(cmd, display=None):
    """Run subprocess with streaming output to display"""
    import subprocess

    process = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, universal_newlines=True
    )

    output_lines = []
    for line in iter(process.stdout.readline, ""):
        line = line.rstrip()
        if line:
            output_lines.append(line)
            if display:
                display.add_output(line)

    process.wait()
    return process.returncode, "\n".join(output_lines)


def sync_current_state(display=None):
    """Sync current git state to remote host"""
    import subprocess
    import tempfile
    import os

    config_manager = get_config()
    config = config_manager.get()
    remote = config["remote"]
    workspace = config["paths"]["workspace"]
    conn_manager = get_connection_manager(config)

    try:
        if subprocess.run(["git", "rev-parse", "--git-dir"], capture_output=True).returncode != 0:
            if display:
                display.add_output("❌ Not in a git repository", important=True)
            else:
                click.echo("❌ Not in a git repository")
            return False

        if display:
            display.add_output("📊 Checking for local changes...")

        has_changes = bool(
            subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
        )
        local_head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()

        if not has_changes:
            if display:
                display.add_output("✅ No local changes, syncing HEAD commit only")

        with tempfile.TemporaryDirectory() as temp_dir:
            bundle_path = os.path.join(temp_dir, "sync.bundle")

            if has_changes:
                if display:
                    display.add_output("📦 Staging local changes...")
                returncode, output = _run_subprocess_streaming(["git", "add", "."], display)
                if returncode != 0:
                    return False

                if display:
                    display.add_output("💾 Creating temporary commit...")
                returncode, output = _run_subprocess_streaming(["git", "commit", "-m", "temp sync"], display)
                if returncode != 0:
                    return False

            if display:
                display.add_output("📦 Creating git bundle...")

            result = subprocess.run(["git", "bundle", "create", bundle_path, "HEAD"], capture_output=True, text=True)

            if has_changes:
                if display:
                    display.add_output("🔄 Resetting temporary commit...")
                returncode, output = _run_subprocess_streaming(["git", "reset", "HEAD~1"], display)

            if result.returncode != 0:
                if display:
                    display.add_output(f"❌ Bundle creation failed: {result.stderr}", important=True)
                else:
                    click.echo(f"❌ Bundle creation failed: {result.stderr}")
                return False

            if display:
                display.add_output("📤 Transferring bundle to remote host...")

            scp_result = subprocess.run(
                [
                    "scp",
                    "-i",
                    remote["ssh_key"],
                    bundle_path,
                    f"{remote['username']}@{remote['host']}:/tmp/sync.bundle",
                ],
                capture_output=True,
            )

            if scp_result.returncode != 0:
                if display:
                    display.add_output("❌ Transfer failed", important=True)
                else:
                    click.echo("❌ Transfer failed")
                return False

            if display:
                display.add_output("🏗️ Initializing remote workspace...")

            init_cmd = f"mkdir -p {workspace} && cd {workspace} && (git status >/dev/null 2>&1 || (git init && git config user.email guardian@localhost && git config user.name Guardian))"
            conn_manager.execute_command(init_cmd)

            if display:
                display.add_output("🔄 Fetching and syncing to local HEAD...")

            sync_cmd = f"""cd {workspace} && 
                git fetch origin --force 2>/dev/null || true &&
                git checkout -f {local_head} 2>/dev/null || git reset --hard {local_head} 2>/dev/null || true &&
                git clean -fd"""

            stdout, stderr = conn_manager.execute_command(sync_cmd)

            if display:
                display.add_output("🔀 Applying local changes...")

            apply_cmd = f"""cd {workspace} && 
                git fetch /tmp/sync.bundle &&
                git reset --hard FETCH_HEAD &&
                rm /tmp/sync.bundle"""
            stdout, stderr = conn_manager.execute_command(apply_cmd)

            if stderr and "error" in stderr.lower():
                if display:
                    display.add_output(f"❌ Apply failed: {stderr}", important=True)
                else:
                    click.echo(f"❌ Apply failed: {stderr}")
                return False

            if display:
                display.add_output("✅ Sync completed successfully")

            return True

    except subprocess.CalledProcessError as e:
        error_msg = f"❌ Git operation failed: {e}"
        if display:
            display.add_output(error_msg, important=True)
        else:
            click.echo(error_msg)
        return False
    except Exception as e:
        error_msg = f"❌ Sync failed: {e}"
        if display:
            display.add_output(error_msg, important=True)
        else:
            click.echo(error_msg)
        return False


def is_vm_running_and_ready():
    """Quick check if VM is running and SSH ready"""
    config_manager = get_config()
    if not config_manager.exists():
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    try:
        # Quick check: VM process running and SSH ready
        check_cmd = f"""
            cd {workspace}/test-vm-instance 2>/dev/null || exit 1
            [ -f vm.pid ] || exit 1
            PID=$(cat vm.pid)
            kill -0 $PID 2>/dev/null || exit 1
            ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null guardian@172.16.0.2 "echo ready" 2>/dev/null
        """
        stdout, stderr = conn_manager.execute_command(check_cmd)
        return "ready" in stdout
    except:
        return False


def sync_code_to_host(display=None):
    """Sync current git state to remote host"""
    return sync_current_state(display)


def ensure_test_vm(display=None):
    """Ensure test VM is built and running (idempotent)"""
    config_manager = get_config()
    if not config_manager.exists():
        if display:
            display.add_output("❌ Not configured. Run 'guardian setup' first.", important=True)
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    # Build VM image if needed
    build_cmd = f"""
        cd {workspace} &&
        echo "🔨 Building TDX test VM..." &&
        /nix/var/nix/profiles/default/bin/nix-build nix/test-vm.nix -o test-vm 2>&1 | sed 's/^/[dim]/' | sed 's/$/[\/dim]/' &&
        echo "✅ VM built: $(readlink test-vm)"
        """

    if display:
        display.set_current_step("build", "Building TDX test VM")
    try:
        for line in conn_manager.execute_command_streaming(build_cmd):
            if line is None:  # Heartbeat signal
                if display:
                    display.send_heartbeat()
            else:
                if display:
                    display.add_output(line)
        if display:
            display.add_output("✅ VM built successfully", important=True)
    except Exception as e:
        if display:
            display.add_output(f"❌ Failed to build test VM: {e}", important=True)
            display.clear_current_step()
        return False

    # Verify network is ready
    if display:
        display.set_current_step("network", "Verifying network configuration")
    if not verify_network_ready():
        if display:
            display.add_output("❌ Network not ready. Setting up networking...", important=True)
        if not setup_host_networking():
            if display:
                display.add_output("❌ Network setup failed", important=True)
                display.clear_current_step()
            return False
    if display:
        display.add_output("✅ Network configuration verified", important=True)

    # Set up and start TDX test VM
    setup_cmd = f"""
        cd {workspace} &&
        echo "📁 Using VM files from: $(readlink test-vm)"
        mkdir -p test-vm-instance &&
        cd test-vm-instance &&
        
        # Copy fresh VM files from Nix store
        echo "📁 Setting up VM files from Nix store..."
        rm -f vmlinux rootfs.img 2>/dev/null || true &&
        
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
        
        # Set permissions
        chmod 644 vmlinux rootfs.img &&
        
        # Kill existing VM if running
        if [ -f vm.pid ] && kill -0 $(cat vm.pid) 2>/dev/null; then
            echo "🔄 Stopping existing VM..."
            kill $(cat vm.pid) || true
            sleep 2
            rm -f vm.pid
        fi &&
        
        # VM files prepared - Firecracker will be started by Python code
        echo "✅ VM files prepared for Firecracker startup"
        """

    if display:
        display.set_current_step("setup", "Setting up and starting TDX test VM")
    try:
        # Execute setup command (file preparation)
        for line in conn_manager.execute_command_streaming(setup_cmd):
            if line is None:  # Heartbeat signal
                if display:
                    display.send_heartbeat()
            else:
                if display:
                    display.add_output(line)

        # Start Firecracker VM using direct API calls
        if not start_firecracker_vm_remote(conn_manager, workspace, display):
            return False

        # Wait for SSH to be ready
        if display:
            display.add_output("⏳ Waiting for VM to boot and SSH to be ready...")

        ssh_ready_cmd = f"""
        cd {workspace}/test-vm-instance &&
        for i in {{1..30}}; do
            if ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null guardian@172.16.0.2 "echo 'ready'" 2>/dev/null; then
                echo "✅ VM ready (attempt $i)"
                break
            fi
            if [ $i -eq 30 ]; then
                echo "❌ VM failed to start after 2.5 minutes"
                exit 1
            fi
            if [ $((i % 5)) -eq 0 ]; then
                echo "Attempt $i/30: Still waiting..."
            fi
            sleep 5
        done
        """

        for line in conn_manager.execute_command_streaming(ssh_ready_cmd):
            if line is None:  # Heartbeat signal
                if display:
                    display.send_heartbeat()
            else:
                if display:
                    display.add_output(line)

        if display:
            display.add_output("✅ TDX test VM started successfully", important=True)
        return True
    except Exception as e:
        if display:
            display.add_output(f"❌ Failed to setup test VM: {e}", important=True)
            display.clear_current_step()
        return False


def firecracker_api_call_ssh(conn_manager, socket_path, endpoint, data, vm_dir):
    """Helper to make Firecracker API calls via SSH"""
    json_data = json.dumps(data)
    cmd = f"""curl -s -X PUT "http://localhost/{endpoint}" --unix-socket {socket_path} -H "Content-Type: application/json" -d '{json_data}' """

    # Log the API call
    conn_manager.execute_command(f'cd {vm_dir} && echo "$(date): API call: {endpoint}" >> vm.log')

    # Execute the API call
    stdout, stderr = conn_manager.execute_command(cmd)

    # Log result
    if stderr:
        conn_manager.execute_command(
            f'cd {vm_dir} && echo "$(date): ❌ API call failed: {endpoint} - {stderr}" >> vm.log'
        )
        raise Exception(f"API call failed: {endpoint} - {stderr}")
    else:
        conn_manager.execute_command(f'cd {vm_dir} && echo "$(date): ✅ API call success: {endpoint}" >> vm.log')

    return stdout


def start_firecracker_vm_remote(conn_manager, workspace_dir, display=None):
    """Start Firecracker VM with direct SSH command execution"""
    vm_dir = f"{workspace_dir}/test-vm-instance"

    if display:
        display.add_output("🔥 Starting Firecracker VM...")

    try:
        # 1. Initialize log and verify files
        conn_manager.execute_command(f'cd {vm_dir} && echo "$(date): Starting Firecracker VM..." > vm.log')
        stdout, stderr = conn_manager.execute_command(f"cd {vm_dir} && ls -la vmlinux rootfs.img")
        if stderr or "vmlinux" not in stdout or "rootfs.img" not in stdout:
            raise Exception("Required VM files missing")

        if display:
            display.add_output("✅ VM files verified")

        # 2. Start Firecracker process
        socket_path = f"/tmp/firecracker-{os.getpid()}.socket"
        conn_manager.execute_command(
            f'cd {vm_dir} && echo "$(date): Starting Firecracker with socket {socket_path}" >> vm.log'
        )
        conn_manager.execute_command(f"cd {vm_dir} && firecracker --api-sock {socket_path} >> vm.log 2>&1 &")

        if display:
            display.add_output("🔥 Firecracker process started")

        # 3. Get Firecracker PID and wait for socket
        time.sleep(2)
        stdout, _ = conn_manager.execute_command("pgrep firecracker")
        if not stdout.strip():
            raise Exception("Firecracker process not found")
        firecracker_pid = stdout.strip().split("\n")[0]

        # Wait for socket
        if display:
            display.add_output("⏳ Waiting for API socket...")
        for i in range(50):
            stdout, _ = conn_manager.execute_command(f'test -S {socket_path} && echo "ready"')
            if "ready" in stdout:
                break
            time.sleep(0.1)
        else:
            conn_manager.execute_command(f"kill {firecracker_pid} 2>/dev/null || true")
            raise Exception("Socket timeout")

        if display:
            display.add_output("✅ API socket ready")

        # 4. Configure VM via API calls (using helper)
        if display:
            display.add_output("⚙️ Configuring boot source...")
        firecracker_api_call_ssh(
            conn_manager,
            socket_path,
            "boot-source",
            {
                "kernel_image_path": f"{vm_dir}/vmlinux",
                "initrd_path": f"{vm_dir}/rootfs.img",
                "boot_args": "console=ttyS0 reboot=k panic=1 pci=off rdinit=/init ip=172.16.0.2::172.16.0.1:255.255.255.252::eth0:off",
            },
            vm_dir,
        )

        if display:
            display.add_output("⚙️ Configuring machine...")
        firecracker_api_call_ssh(
            conn_manager, socket_path, "machine-config", {"vcpu_count": 2, "mem_size_mib": 2048}, vm_dir
        )

        if display:
            display.add_output("⚙️ Configuring network...")
        firecracker_api_call_ssh(
            conn_manager,
            socket_path,
            "network-interfaces/eth0",
            {"iface_id": "eth0", "guest_mac": "06:00:AC:10:00:02", "host_dev_name": "tap0"},
            vm_dir,
        )

        if display:
            display.add_output("🚀 Starting VM instance...")
        firecracker_api_call_ssh(conn_manager, socket_path, "actions", {"action_type": "InstanceStart"}, vm_dir)

        # 5. Save PID and log success
        conn_manager.execute_command(f"cd {vm_dir} && echo {firecracker_pid} > vm.pid")
        conn_manager.execute_command(
            f'cd {vm_dir} && echo "$(date): ✅ Firecracker VM started (PID: {firecracker_pid})" >> vm.log'
        )

        if display:
            display.add_output(f"✅ Firecracker VM started (PID: {firecracker_pid})")
            display.add_output("🌐 Guest IP: 172.16.0.2")
            display.add_output("🔑 SSH: guardian@172.16.0.2")

        return True

    except Exception as e:
        if display:
            display.add_output(f"❌ Failed to start Firecracker: {e}", important=True)
        # Log the error
        try:
            conn_manager.execute_command(f'cd {vm_dir} && echo "$(date): ❌ Error: {e}" >> vm.log')
        except:
            pass  # Don't fail if logging fails
        return False


def sync_code_to_vm(display=None):
    """Sync code from host workspace to running VM"""
    config_manager = get_config()
    if not config_manager.exists():
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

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

    if display:
        display.set_current_step("sync_vm", "Syncing code to test VM")
    try:
        stdout, stderr = conn_manager.execute_command(sync_cmd)
        if stderr and "error" in stderr.lower():
            if display:
                display.add_output(f"❌ Failed to sync to test VM: {stderr}", important=True)
                display.clear_current_step()
            return False
        if display:
            display.add_output("✅ Code synced to test VM", important=True)
            display.clear_current_step()
        return True
    except Exception as e:
        if display:
            display.add_output(f"❌ Test VM sync failed: {e}", important=True)
            display.clear_current_step()
        return False


def sync_and_ensure_test_vm(logger=None):
    """Legacy function - use modular functions instead"""
    display = launch_tui(logger, "guardian vm launch")

    def work_function(display):
        """Work function that runs in worker thread"""
        # Sync current state to remote
        display.set_current_step("sync", "Syncing code to remote host")
        if not sync_code_to_host(display):
            display.add_output("❌ Failed to sync code", important=True)
            display.clear_current_step()
            return False
        display.add_output("✓ Code synced successfully", important=True)

        # Ensure VM is running
        if not ensure_test_vm(display):
            return False

        # Sync code to VM
        if not sync_code_to_vm(display):
            return False

        return True

    # Execute the work using the new concurrent pattern
    result = None
    with display.live_display() as execute_work:
        result = execute_work(work_function)
    return result if result is not None else False


@vm.command()
@click.argument("vm-id", required=False, default=TEST_VM_NAME)
@click.option("--follow", "-f", is_flag=True, help="Follow log output")
def logs(vm_id, follow):
    """Show VM logs"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    if follow:
        cmd = f"cd {workspace}/test-vm-instance && tail -f vm.log 2>/dev/null || echo 'No logs found'"
        try:
            for line in conn_manager.execute_command_streaming(cmd):
                if line is not None:  # Skip heartbeat signals for simple echo
                    click.echo(line)
        except KeyboardInterrupt:
            click.echo("\n📝 Log following stopped")
        except Exception as e:
            click.echo(f"❌ Failed to follow logs: {e}")
    else:
        cmd = f"cd {workspace}/test-vm-instance && cat vm.log 2>/dev/null || echo 'No logs found'"
        try:
            stdout, stderr = conn_manager.execute_command(cmd)
            click.echo(stdout)
        except Exception as e:
            click.echo(f"❌ Failed to show logs: {e}")


@vm.command()
def status():
    """Show detailed VM status"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    cmd = f"""
    cd {workspace}/test-vm-instance 2>/dev/null || {{ echo "❌ VM instance not found"; exit 1; }}
    
    if [ -f vm.pid ]; then
        PID=$(cat vm.pid)
        if kill -0 $PID 2>/dev/null; then
            UPTIME=$(ps -o etime= -p $PID | tr -d ' ')
            MEM=$(ps -o rss= -p $PID | tr -d ' ')
            echo "🟢 VM Running"
            echo "PID: $PID"
            echo "Uptime: $UPTIME"
            echo "Memory: ${{MEM}}KB"
            
            # Test SSH connectivity
            if ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no guardian@172.16.0.2 "echo ready" 2>/dev/null; then
                echo "SSH: ✅ Ready"
            else
                echo "SSH: ❌ Not ready"
            fi
        else
            echo "🔴 VM Dead (PID $PID stale)"
        fi
    else
        echo "⚫ VM Stopped (no PID file)"
    fi
    """

    try:
        stdout, stderr = conn_manager.execute_command(cmd)
        click.echo(stdout)
    except Exception as e:
        click.echo(f"❌ Failed to check status: {e}")


@vm.command()
def kill():
    """Force kill VM and cleanup orphaned processes"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    cmd = f"""
    echo "🔪 Enhanced VM kill..."
    cd {workspace} 2>/dev/null || {{ echo "❌ Workspace not found"; exit 1; }}
    
    # 1. Kill specific VM instance
    if [ -d test-vm-instance ] && [ -f test-vm-instance/vm.pid ]; then
        PID=$(cat test-vm-instance/vm.pid)
        if kill -0 $PID 2>/dev/null; then
            echo "🔪 Killing VM (PID $PID)..."
            kill -TERM $PID
            sleep 3
            if kill -0 $PID 2>/dev/null; then
                kill -9 $PID
            fi
            rm -f test-vm-instance/vm.pid
            echo "✅ VM killed"
        else
            echo "⚫ VM already dead (removing stale PID)"
            rm -f test-vm-instance/vm.pid
        fi
    else
        echo "⚫ No VM PID file found"
    fi
    
    # 2. Kill orphaned firecracker processes
    echo "🧹 Cleaning up orphaned Firecracker processes..."
    ALL_FC_PIDS=$(pgrep -f firecracker 2>/dev/null || true)
    
    if [ -n "$ALL_FC_PIDS" ]; then
        for pid in $ALL_FC_PIDS; do
            # Check if this PID has an associated socket
            SOCKET=$(ps -p $pid -o args --no-headers 2>/dev/null | grep -o '/tmp/firecracker-[0-9]*.socket' || true)
            if [ -n "$SOCKET" ]; then
                echo "🗑️  Killing orphaned Firecracker process (PID $pid)"
                kill -9 $pid 2>/dev/null || true
                # Clean up its socket
                rm -f "$SOCKET" 2>/dev/null || true
            fi
        done
        echo "✅ Orphaned processes cleaned up"
    else
        echo "✅ No Firecracker processes found"
    fi
    """

    try:
        stdout, stderr = conn_manager.execute_command(cmd)
        click.echo(stdout)
    except Exception as e:
        click.echo(f"❌ Failed to kill VM: {e}")


def cleanup_vm_resources(display=None):
    """Enhanced cleanup of VM resources, processes, and sockets (reusable function)"""
    config_manager = get_config()
    if not config_manager.exists():
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    cmd = f"""
    echo "🧹 Enhanced VM cleanup..."
    cd {workspace} 2>/dev/null || {{ echo "❌ Workspace not found"; exit 1; }}
    
    # 1. Kill active VMs first (graceful)
    if [ -d test-vm-instance ] && [ -f test-vm-instance/vm.pid ]; then
        PID=$(cat test-vm-instance/vm.pid)
        if kill -0 $PID 2>/dev/null; then
            echo "🔪 Stopping active VM (PID $PID)..."
            kill -TERM $PID
            sleep 3
            kill -9 $PID 2>/dev/null || true
        fi
        rm -f test-vm-instance/vm.pid
    fi
    
    # 2. Kill ALL firecracker processes (including orphaned ones)
    echo "🔥 Killing all Firecracker processes..."
    pkill -f firecracker 2>/dev/null || true
    sleep 2
    
    # 3. Force kill any remaining firecracker processes
    pgrep -f firecracker | xargs -r kill -9 2>/dev/null || true
    
    # 4. Clean up Firecracker API sockets (orphaned sockets)
    echo "🧹 Cleaning up Firecracker sockets..."
    rm -f /tmp/firecracker-*.socket
    
    # 5. Release TAP interface completely
    echo "🌐 Releasing TAP interface..."
    sudo ip link delete tap0 2>/dev/null || true
    
    # 6. Clean up VM files
    echo "📁 Cleaning up VM files..."
    rm -rf test-vm-instance/
    rm -f test-vm
    
    # 7. Verify cleanup
    REMAINING=$(pgrep -f firecracker 2>/dev/null | wc -l)
    if [ "$REMAINING" -eq 0 ]; then
        echo "✅ All Firecracker processes cleaned up"
    else
        echo "⚠️  $REMAINING Firecracker processes still running"
    fi
    
    SOCKETS=$(ls /tmp/firecracker-*.socket 2>/dev/null | wc -l)
    if [ "$SOCKETS" -eq 0 ]; then
        echo "✅ All Firecracker sockets cleaned up"
    else
        echo "⚠️  $SOCKETS Firecracker sockets remain"
    fi
    
    echo "✅ Enhanced cleanup complete"
    """

    try:
        if display:
            for line in conn_manager.execute_command_streaming(cmd):
                if line is None:  # Heartbeat signal
                    display.send_heartbeat()
                else:
                    display.add_output(line)
        else:
            stdout, stderr = conn_manager.execute_command(cmd)
            click.echo(stdout)
        return True
    except Exception as e:
        error_msg = f"❌ Failed to cleanup: {e}"
        if display:
            display.add_output(error_msg, important=True)
        else:
            click.echo(error_msg)
        return False


@vm.command()
def cleanup():
    """Enhanced cleanup of VM resources, processes, and sockets"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    cleanup_vm_resources()
