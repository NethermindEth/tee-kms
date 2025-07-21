"""VM management commands for Guardian CLI"""

import click
import subprocess
import tempfile
import os
import time
import json
from .utils import remote_execute, load_config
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
    """List all running Firecracker VMs"""
    from .utils import format_table

    config = load_config()
    workspace = config["paths"]["workspace"]

    check_cmd = f"""
    cd {workspace}
    if [ -d test-vm-instance ] && [ -f test-vm-instance/vm.pid ]; then
        PID=$(cat test-vm-instance/vm.pid 2>/dev/null)
        if [ -n "$PID" ] && kill -0 $PID 2>/dev/null; then
            UPTIME=$(ps -o etime= -p $PID 2>/dev/null | tr -d ' ')
            TAP_IP=$(ip addr show tap0 2>/dev/null | grep 'inet ' | awk '{{print $2}}' | cut -d'/' -f1 || echo "N/A")
            echo "test-vm-instance|🟢 Running|PID:$PID Up:$UPTIME 2GB/2vCPU tap0:$TAP_IP"
        else
            echo "test-vm-instance|🔴 Dead|PID:$PID (stale)"
        fi
    elif [ -d test-vm-instance ]; then
        echo "test-vm-instance|⚫ Stopped|No PID file"
    else
        echo "none|⚫ None|No VM instances found"
    fi
    """

    try:
        result = remote_execute(config, check_cmd)
        if result.stdout.strip():
            table_rows = [
                line.split("|")[:3] if "|" in line else [line, "", ""] for line in result.stdout.strip().split("\n")
            ]
            headers = ["🖥️ VM Name", "Status", "Details"]
            click.echo(format_table(table_rows, headers))

        if result.stderr and "pgrep" not in result.stderr and "ps" not in result.stderr:
            click.echo(f"⚠️  {result.stderr}")
        if result.returncode != 0:
            click.echo(f"❌ Command failed with exit code {result.returncode}")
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

    config = load_config()
    workspace = config["paths"]["workspace"]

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

        with tempfile.TemporaryDirectory() as temp_dir:
            bundle_path = os.path.join(temp_dir, "sync.bundle")

            if has_changes:
                if display:
                    display.add_output("📦 Creating stash...")
                result = subprocess.run(["git", "stash", "push", "-u", "-m", "sync"], capture_output=True, text=True)
                if result.returncode != 0:
                    return False

                if display:
                    display.add_output("📦 Creating git bundle...")
                result = subprocess.run(
                    ["git", "bundle", "create", bundle_path, "HEAD", "refs/stash"], capture_output=True, text=True
                )

                if display:
                    display.add_output("🔄 Restoring working tree...")
                subprocess.run(["git", "stash", "pop"], capture_output=True)
            else:
                if display:
                    display.add_output("📦 Creating git bundle...")
                result = subprocess.run(
                    ["git", "bundle", "create", bundle_path, "HEAD"], capture_output=True, text=True
                )

            if result.returncode != 0:
                if display:
                    display.add_output(f"❌ Bundle creation failed: {result.stderr}", important=True)
                else:
                    click.echo(f"❌ Bundle creation failed: {result.stderr}")
                return False

            if display:
                display.add_output("📤 Transferring bundle to remote host...")

            remote = config["remote"]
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
            remote_execute(config, init_cmd)

            if has_changes:
                if display:
                    display.add_output("🔀 Applying changes...")
                apply_cmd = f"""cd {workspace} &&
                    git fetch --force /tmp/sync.bundle HEAD:temp refs/stash:refs/stash &&
                    git reset --hard temp &&
                    git diff refs/stash^1 refs/stash | git apply --whitespace=fix &&
                    rm /tmp/sync.bundle"""
            else:
                if display:
                    display.add_output("🔀 Applying changes...")
                apply_cmd = f"""cd {workspace} &&
                    git fetch --force /tmp/sync.bundle &&
                    git reset --hard FETCH_HEAD &&
                    rm /tmp/sync.bundle"""

            result = remote_execute(config, apply_cmd)
            if result.returncode != 0:
                error_msg = result.stderr or result.stdout or "Unknown error"
                if display:
                    display.add_output(f"❌ Apply failed: {error_msg}", important=True)
                else:
                    click.echo(f"❌ Apply failed: {error_msg}")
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
    config = load_config()
    workspace = config["paths"]["workspace"]

    try:
        # Quick check: VM process running and SSH ready
        check_cmd = f"""
            cd {workspace}/test-vm-instance 2>/dev/null || exit 1
            [ -f vm.pid ] || exit 1
            PID=$(cat vm.pid)
            kill -0 $PID 2>/dev/null || exit 1
            ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@172.16.0.2 "echo ready" 2>/dev/null
        """
        result = remote_execute(config, check_cmd.strip())
        return "ready" in result.stdout
    except:
        return False


def sync_code_to_host(display=None):
    """Sync current git state to remote host"""
    return sync_current_state(display)


def ensure_test_vm(display=None):
    """Ensure test VM is built and running (idempotent)"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    # Build VM image if needed
    build_cmd = f"""
        cd {workspace} &&
        echo "🔨 Building TDX test VM..." &&
        /nix/var/nix/profiles/default/bin/nix-build nix/test-vm.nix -o test-vm 2>&1 | sed 's|^|[dim]|' | sed 's|$|[/dim]|' &&
        echo "✅ VM built: $(readlink test-vm)"
        """

    if display:
        display.set_current_step("build", "Building TDX test VM")
    try:
        for line in remote_execute(config, build_cmd.strip(), streaming=True):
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

    # Create code volume
    if display:
        display.set_current_step("volume", "Creating code volume")
    if not create_code_volume(workspace, display):
        if display:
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
        for line in remote_execute(config, setup_cmd.strip(), streaming=True):
            if line is None:  # Heartbeat signal
                if display:
                    display.send_heartbeat()
            else:
                if display:
                    display.add_output(line)

        # Start Firecracker VM using direct API calls
        if not start_firecracker_vm_remote(workspace, display):
            return False

        # Wait for SSH to be ready (Firecracker VMs boot very fast, max 10 seconds)
        if display:
            display.add_output("⏳ Waiting for VM to boot and SSH to be ready...")

        ssh_ready_cmd = f"""
        cd {workspace}/test-vm-instance &&
        for i in {{1..10}}; do
            if ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@172.16.0.2 "echo 'ready'" 2>/dev/null; then
                echo "✅ VM ready (attempt $i)"
                break
            fi
            if [ $i -eq 10 ]; then
                echo "❌ VM failed to start after 10 seconds"
                exit 1
            fi
            if [ $((i % 3)) -eq 0 ]; then
                echo "Attempt $i/10: Still waiting..."
            fi
            sleep 1
        done
        """

        for line in remote_execute(config, ssh_ready_cmd.strip(), streaming=True):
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


def call_firecracker_api(config, socket_path, endpoint, data, vm_dir):
    json_data = json.dumps(data)
    cmd = f"""timeout 10 curl -s -X PUT "http://localhost/{endpoint}" --unix-socket {socket_path} -H "Content-Type: application/json" -d '{json_data}' """
    remote_execute(config, f'cd {vm_dir} && echo "$(date): API call: {endpoint}" >> vm.log')
    result = remote_execute(config, cmd, timeout=15)
    if result.returncode != 0 or result.stderr:
        error_msg = result.stderr or f"Command failed with exit code {result.returncode}"
        remote_execute(config, f'cd {vm_dir} && echo "$(date): ❌ API call failed: {endpoint} - {error_msg}" >> vm.log')
        raise Exception(f"API call failed: {endpoint} - {error_msg}")
    else:
        remote_execute(config, f'cd {vm_dir} && echo "$(date): ✅ API call success: {endpoint}" >> vm.log')
    return result.stdout


def start_firecracker_vm_remote(workspace_dir, display):
    """Start Firecracker VM with direct SSH command execution"""
    vm_dir = f"{workspace_dir}/test-vm-instance"
    config = load_config()

    display.add_output("🔥 Starting Firecracker VM...")

    try:
        remote_execute(config, f'cd {vm_dir} && echo "$(date): Starting Firecracker VM..." > vm.log')
        remote_execute(config, "rm -f /tmp/firecracker-*.socket")

        timestamp_result = remote_execute(config, "date +%s%N | cut -b1-13")
        timestamp = timestamp_result.stdout.strip()
        socket_path = f"/tmp/firecracker-{timestamp}.socket"

        remote_execute(
            config, f"cd {vm_dir} && (firecracker --api-sock {socket_path} >> vm.log 2>&1 &) && sleep 0.1", timeout=5
        )
        time.sleep(0.5)

        pid_result = remote_execute(config, f'pgrep -f "firecracker --api-sock {socket_path}"')
        firecracker_pid = pid_result.stdout.strip()

        if not firecracker_pid:
            raise Exception("Failed to start Firecracker process")

        remote_execute(
            config,
            f'cd {vm_dir} && echo "$(date): Started Firecracker PID {firecracker_pid} with socket {socket_path}" >> vm.log',
        )

        display.add_output("⏳ Waiting for API socket...")

        for i in range(50):
            try:
                result = remote_execute(
                    config,
                    f'timeout 2 curl -s --unix-socket {socket_path} http://localhost/ >/dev/null 2>&1 && echo "ready"',
                )
                if "ready" in result.stdout:
                    break
            except:
                pass
            if i < 49:
                time.sleep(0.1)
        else:
            remote_execute(config, f"kill {firecracker_pid} 2>/dev/null || true")
            raise Exception("API socket timeout")

        display.add_output("⚙️ Configuring boot source...")

        call_firecracker_api(
            config,
            socket_path,
            "boot-source",
            {
                "kernel_image_path": f"{vm_dir}/vmlinux",
                "initrd_path": f"{vm_dir}/rootfs.img",
                "boot_args": "console=ttyS0 reboot=k panic=1 pci=off rdinit=/init ip=172.16.0.2::172.16.0.1:255.255.255.252::eth0:off",
            },
            vm_dir,
        )

        display.add_output("⚙️ Configuring machine (2GB/2vCPU)...")

        call_firecracker_api(config, socket_path, "machine-config", {"vcpu_count": 2, "mem_size_mib": 2048}, vm_dir)

        display.add_output("⚙️ Configuring network interface...")

        call_firecracker_api(
            config,
            socket_path,
            "network-interfaces/eth0",
            {"iface_id": "eth0", "guest_mac": "06:00:AC:10:00:02", "host_dev_name": "tap0"},
            vm_dir,
        )

        display.add_output("💾 Mounting code drive...")
        mount_code_drive(socket_path, workspace_dir, vm_dir)
        display.add_output("✅ Code drive mounted as /dev/vdb")

        display.add_output("🦀 Mounting Rust toolchain drive...")
        mount_rust_toolchain(socket_path, workspace_dir, vm_dir)
        display.add_output("✅ Rust toolchain mounted as /dev/vdc")

        display.add_output("🚀 Starting VM...")

        time.sleep(0.015)
        call_firecracker_api(config, socket_path, "actions", {"action_type": "InstanceStart"}, vm_dir)

        # Brief delay after InstanceStart before proceeding (Firecracker recommendation)
        time.sleep(0.1)

        remote_execute(config, f"cd {vm_dir} && echo {firecracker_pid} > vm.pid")
        remote_execute(
            config, f'cd {vm_dir} && echo "$(date): ✅ Firecracker VM started (PID: {firecracker_pid})" >> vm.log'
        )

        display.add_output(f"✅ Firecracker VM started (PID: {firecracker_pid})")
        display.add_output("🌐 Guest IP: 172.16.0.2")
        display.add_output("🔑 SSH: root@172.16.0.2")

        # Mount code volume inside VM after it boots
        display.add_output("📁 Mounting code volume in VM...")
        if not mount_in_vm(workspace_dir, display):
            return False

        return True

    except Exception as e:
        display.add_output(f"❌ Failed to start Firecracker: {e}", important=True)
        # Log the error
        try:
            remote_execute(config, f'cd {vm_dir} && echo "$(date): ❌ Error: {e}" >> vm.log')
        except:
            pass  # Don't fail if logging fails
        return False


def create_code_volume(workspace, display):
    """Bundle code into ext4 volume - super simple"""
    config = load_config()

    cmd = f"""
    cd {workspace} &&
    rm -f code.ext4 &&
    SIZE=$(du -sm . --exclude=target --exclude=.git --exclude=test-vm --exclude=test-vm-instance | cut -f1) &&
    dd if=/dev/zero of=code.ext4 bs=1M count=$((SIZE + 100)) &&
    mkfs.ext4 -F code.ext4 &&
    mkdir -p /tmp/mount && sudo mount code.ext4 /tmp/mount &&
    sudo cp -r . /tmp/mount/ --exclude=.git --exclude=code.ext4 --exclude=test-vm --exclude=test-vm-instance &&
    sudo umount /tmp/mount && rmdir /tmp/mount
    """

    try:
        for line in remote_execute(config, cmd.strip(), streaming=True):
            if line is None:
                display.send_heartbeat()
            else:
                display.add_output(line)
        display.add_output("✅ Code volume created")
        return True
    except Exception as e:
        display.add_output(f"❌ Failed to create code volume: {e}", important=True)
        return False


def mount_code_drive(socket_path, workspace, vm_dir):
    """Mount ext4 as drive in Firecracker VM"""
    config = load_config()

    call_firecracker_api(
        config,
        socket_path,
        "drives/code",
        {
            "drive_id": "code",
            "path_on_host": f"{workspace}/code.ext4",
            "is_root_device": False,
            "is_read_only": False,
            "io_engine": "Sync",
        },
        vm_dir,
    )

    return True


def mount_rust_toolchain(socket_path, workspace, vm_dir):
    """Mount rust-toolchain.img as drive in Firecracker VM"""
    config = load_config()

    call_firecracker_api(
        config,
        socket_path,
        "drives/rust",
        {
            "drive_id": "rust",
            "path_on_host": f"{workspace}/test-vm/rust-toolchain.img",
            "is_root_device": False,
            "is_read_only": True,  # Read-only mount
            "io_engine": "Sync",
        },
        vm_dir,
    )

    return True


def mount_in_vm(workspace, display):
    """Mount both code and Rust toolchain drives inside the VM"""
    config = load_config()

    cmd = f"""
    cd {workspace}/test-vm-instance &&
    ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@172.16.0.2 "
        mkdir -p /workspace /opt/rust &&
        mount /dev/vdb /workspace &&
        mount -o ro /dev/vdc /opt/rust &&
        echo 'Code mounted at /workspace' &&
        echo 'Rust toolchain mounted at /opt/rust'
    "
    """

    try:
        remote_execute(config, cmd.strip())
        display.add_output("✅ Code mounted at /workspace")
        display.add_output("✅ Rust toolchain mounted at /opt/rust")
        return True
    except Exception as e:
        display.add_output(f"❌ Failed to mount in VM: {e}", important=True)
        return False


def sync_code_to_vm(display=None):
    """Legacy function - now handled by volume mounting"""
    if display:
        display.add_output("✅ Code available via mounted volume", important=True)
    return True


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
    config = load_config()
    workspace = config["paths"]["workspace"]

    if follow:
        cmd = f"cd {workspace}/test-vm-instance && tail -f vm.log 2>/dev/null || echo 'No logs found'"
        try:
            for line in remote_execute(config, cmd.strip(), streaming=True):
                if line is not None:  # Skip heartbeat signals for simple echo
                    click.echo(line)
        except KeyboardInterrupt:
            click.echo("\n📝 Log following stopped")
        except Exception as e:
            click.echo(f"❌ Failed to follow logs: {e}")
    else:
        cmd = f"cd {workspace}/test-vm-instance && cat vm.log 2>/dev/null || echo 'No logs found'"
        try:
            result = remote_execute(config, cmd)
            click.echo(result.stdout)
        except Exception as e:
            click.echo(f"❌ Failed to show logs: {e}")


@vm.command()
def status():
    """Show detailed VM status"""
    config = load_config()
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
            if ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no root@172.16.0.2 "echo ready" 2>/dev/null; then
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
        result = remote_execute(config, cmd)
        click.echo(result.stdout)
    except Exception as e:
        click.echo(f"❌ Failed to check status: {e}")


@vm.command()
def kill():
    """Force kill VM and cleanup orphaned processes"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    cmd = f"""
    echo "🔪 VM kill..."
    cd {workspace} 2>/dev/null || {{ echo "❌ Workspace not found"; exit 1; }}
    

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
        result = remote_execute(config, cmd)
        click.echo(result.stdout)
    except Exception as e:
        click.echo(f"❌ Failed to kill VM: {e}")


def cleanup_vm_resources(display=None):
    """cleanup of VM resources, processes, and sockets (reusable function)"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    cmd = f"""
    echo "🧹 VM cleanup..."
    cd {workspace} 2>/dev/null || {{ echo "❌ Workspace not found"; exit 1; }}
    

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
    

    echo "🔥 Killing all Firecracker processes..."
    pkill -f firecracker 2>/dev/null || true
    sleep 2
    

    pgrep -f firecracker | xargs -r kill -9 2>/dev/null || true
    

    echo "🧹 Cleaning up Firecracker sockets..."
    rm -f /tmp/firecracker-*.socket
    

    echo "🌐 Releasing TAP interface..."
    sudo ip link delete tap0 2>/dev/null || true
    

    echo "📁 Cleaning up VM files..."
    rm -rf test-vm-instance/
    rm -f test-vm
    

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
    
    echo "✅ cleanup complete"
    """

    try:
        if display:
            for line in remote_execute(config, cmd.strip(), streaming=True):
                if line is None:  # Heartbeat signal
                    display.send_heartbeat()
                else:
                    display.add_output(line)
        else:
            result = remote_execute(config, cmd)
            click.echo(result.stdout)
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
    """cleanup of VM resources, processes, and sockets"""
    cleanup_vm_resources()


@vm.command()
def diagnose():
    """Diagnostic for Firecracker issues"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    click.echo("🔍 FIRECRACKER DIAGNOSTIC")

    # Process status
    try:
        result = remote_execute(
            config,
            """
        pgrep -f firecracker >/dev/null && echo "✅ Firecracker running" || echo "❌ No Firecracker processes"
        for pid in $(pgrep -f firecracker 2>/dev/null); do
            echo "PID $pid: $(ps -o pid,rss,etime,cmd -p $pid --no-headers)"
        done
        """,
        )
        click.echo(result.stdout)
    except Exception as e:
        click.echo(f"❌ Process check failed: {e}")

    # Socket connectivity
    try:
        result = remote_execute(
            config,
            """
        for socket in /tmp/firecracker-*.socket; do
            if [ -S "$socket" ]; then
                if timeout 2 curl -s --unix-socket "$socket" http://localhost/ >/dev/null 2>&1; then
                    echo "✅ $socket - WORKING"
                else
                    echo "❌ $socket - FAILED"
                fi
            fi
        done
        """,
        )
        click.echo(result.stdout)
    except Exception as e:
        click.echo(f"❌ Socket test failed: {e}")

    # VM status
    try:
        result = remote_execute(
            config,
            f"""
        cd {workspace}/test-vm-instance 2>/dev/null || {{ echo "❌ No VM instance"; exit 0; }}
        [ -f vm.pid ] && echo "✅ PID file exists" || echo "❌ No PID file"
        [ -f vm.log ] && echo "Last log: $(tail -1 vm.log)" || echo "❌ No log file"
        """,
        )
        click.echo(result.stdout)
    except Exception as e:
        click.echo(f"❌ VM check failed: {e}")

    # Network
    try:
        result = remote_execute(
            config,
            """
        ip link show tap0 >/dev/null 2>&1 && echo "✅ tap0 interface exists" || echo "❌ No tap0 interface"
        """,
        )
        click.echo(result.stdout)
    except Exception as e:
        click.echo(f"❌ Network check failed: {e}")
