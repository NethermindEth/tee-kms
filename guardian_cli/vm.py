"""VM management commands for Guardian CLI"""

import click
import time
import json
from .utils import remote_execute, load_config
from .network import verify_network_ready, setup_host_networking

# Test VM constants (QEMU)
TEST_VM_NAME = "test-vm"
TEST_VM_IP = "10.0.2.15"  # QEMU user networking default guest IP
QEMU_SSH_PORT = 2222      # Host port forwarded to guest SSH


@click.group()
def vm():
    """VM management and observability"""
    pass


@vm.command()
def list():
    """List all running QEMU VMs"""
    from .utils import format_table

    config = load_config()
    workspace = config["paths"]["workspace"]

    check_cmd = f"""
    cd {workspace}
    if [ -d test-vm-instance ] && [ -f test-vm-instance/vm.pid ]; then
        PID=$(cat test-vm-instance/vm.pid 2>/dev/null)
        if [ -n "$PID" ] && kill -0 $PID 2>/dev/null; then
            UPTIME=$(ps -o etime= -p $PID 2>/dev/null | tr -d ' ')
            echo "test-vm-instance|🟢 Running|PID:$PID Up:$UPTIME 4GB/2vCPU SSH:localhost:{QEMU_SSH_PORT}"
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


def is_vm_running_and_ready():
    """Quick check if VM is running and SSH ready"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    try:
        # Quick check: VM process running and SSH ready (QEMU)
        check_cmd = f"""
            cd {workspace}/test-vm-instance 2>/dev/null || exit 1
            [ -f vm.pid ] || exit 1
            PID=$(cat vm.pid)
            kill -0 $PID 2>/dev/null || exit 1
            ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p {QEMU_SSH_PORT} root@localhost "echo ready" 2>/dev/null
        """
        result = remote_execute(config, check_cmd.strip())
        return "ready" in result.stdout
    except:
        return False


def build_vm(vm_nix_file_path: str, display) -> bool:
    config = load_config()
    display.set_current_step("build", f"Building VM: {vm_nix_file_path}")
    build_cmd = f"""
        cd {config["paths"]["workspace"]} &&
        /nix/var/nix/profiles/default/bin/nix-build {vm_nix_file_path} -o test-vm 2>&1 | sed 's|^|[dim]|' | sed 's|$|[/dim]|'
    """
    try:
        for line in remote_execute(config, build_cmd.strip(), streaming=True):
            if line is None:  # Heartbeat signal
                display.send_heartbeat()
            else:
                display.add_output(line)
        display.add_output("✅ VM built successfully")
        display.clear_current_step()
        return True
    except Exception as e:
        display.add_output(f"❌ Failed to build VM: {e}")
        display.clear_current_step()
        return False


def ensure_test_vm(display=None):
    """Ensure test VM is built and running (idempotent)"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    if not build_vm("nix/test-vm.nix", display):
        return False

    # Create code image
    if not create_code_volume(workspace, display):
        return False

    # Verify network is ready
    if display:
        display.set_current_step("network", "Verifying network configuration")
    if not verify_network_ready():
        if display:
            display.add_output("❌ Network not ready. Setting up networking...")
        if not setup_host_networking():
            if display:
                display.add_output("❌ Network setup failed")
                display.clear_current_step()
            return False
    if display:
        display.add_output("✅ Network configuration verified")

        # Set up and start QEMU TDX test VM
        setup_cmd = f"""
        cd {workspace} &&
        echo "📁 Using VM files from: $(readlink test-vm)"
        mkdir -p test-vm-instance &&
        cd test-vm-instance &&
        
        # Copy all VM artifacts from single Nix build
        echo "📁 Setting up VM files from Nix store..."
        rm -f vmlinux rootfs.img cargo-toolchain.ext4 2>/dev/null || true &&
        
        # Copy all 3 artifacts from the unified build
        cp -L ../test-vm/vmlinux . && echo "✅ Copied vmlinux" &&
        cp -L ../test-vm/rootfs.img . && echo "✅ Copied rootfs.img" &&
        cp -L ../test-vm/cargo-toolchain.ext4 . && echo "✅ Copied cargo-toolchain.ext4" &&
        
        # Set permissions
        chmod 644 vmlinux rootfs.img cargo-toolchain.ext4 &&
        
        # Kill existing VM if running
        if [ -f vm.pid ] && kill -0 $(cat vm.pid) 2>/dev/null; then
            echo "🔄 Stopping existing VM..."
            kill $(cat vm.pid) || true
            sleep 2
            rm -f vm.pid
        fi &&
        
        # VM files prepared - QEMU will be started by Python code
        echo "✅ VM files prepared for QEMU TDX startup"
        """

    if display:
        display.set_current_step("setup", "Setting up and starting QEMU TDX test VM")
    try:
        # Execute setup command (file preparation)
        for line in remote_execute(config, setup_cmd.strip(), streaming=True):
            if line is None:  # Heartbeat signal
                if display:
                    display.send_heartbeat()
            else:
                if display:
                    display.add_output(line)

        # Start QEMU TDX VM
        if not start_qemu_tdx_vm_remote(workspace, display):
            return False

        # Wait for SSH to be ready (QEMU VMs take longer to boot, max 30 seconds)
        if display:
            display.add_output("⏳ Waiting for QEMU VM to boot and SSH to be ready...")

        ssh_ready_cmd = f"""
        cd {workspace}/test-vm-instance &&
        for i in {{1..30}}; do
            if ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p {QEMU_SSH_PORT} root@localhost "echo 'ready'" 2>/dev/null; then
                echo "✅ VM ready (attempt $i)"
                break
            fi
            if [ $i -eq 30 ]; then
                echo "❌ VM failed to start after 30 seconds"
                exit 1
            fi
            if [ $((i % 5)) -eq 0 ]; then
                echo "Attempt $i/30: Still waiting..."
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
            display.add_output("✅ QEMU TDX test VM started successfully")
        return True
    except Exception as e:
        if display:
            display.add_output(f"❌ Failed to setup test VM: {e}")
            display.clear_current_step()
        return False

def start_qemu_tdx_vm_remote(workspace_dir, display):
    """Start QEMU TDX VM with direct command execution"""
    vm_dir = f"{workspace_dir}/test-vm-instance"
    config = load_config()

    display.add_output("🚀 Starting QEMU TDX VM...")

    try:
        remote_execute(config, f'cd {vm_dir} && echo "$(date): Starting QEMU TDX VM..." > vm.log')
        
        # Kill any existing QEMU processes
        remote_execute(config, "pkill -f qemu-system-x86_64 2>/dev/null || true")
        time.sleep(1)

        display.add_output("⚙️ Configuring QEMU TDX parameters...")

        # Build QEMU command with TDX support (based on kata-containers research)
        qemu_cmd = f"""
        cd {vm_dir} &&
        qemu-system-x86_64 \\
            -machine q35,kernel_irqchip=split,confidential-guest-support=tdx0 \\
            -object tdx-guest,id=tdx0 \\
            -cpu host,+kvm_pv_unhalt,+kvm_pv_eoi,host-phys-bits=true \\
            -enable-kvm \\
            -m 4G \\
            -smp 2 \\
            -kernel vmlinux \\
            -initrd rootfs.img \\
            -append "console=ttyS0 root=/dev/ram0 rw quiet" \\
            -drive file=code.ext4,format=raw,if=virtio \\
            -drive file=cargo-toolchain.ext4,format=raw,if=virtio,readonly=on \\
            -netdev user,id=net0,hostfwd=tcp::{QEMU_SSH_PORT}-:22 \\
            -device virtio-net-pci,netdev=net0 \\
            -serial stdio \\
            -monitor unix:/tmp/qemu-monitor.sock,server,nowait \\
            -daemonize \\
            -pidfile vm.pid \\
            >> vm.log 2>&1
        """

        # Mount test binaries drive if it exists
        test_binaries_path = f"{vm_dir}/test-binaries.ext4"
        check_test_binaries = remote_execute(config, f"test -f {test_binaries_path} && echo 'exists'")
        if "exists" in check_test_binaries.stdout:
            display.add_output("🧪 Adding test binaries drive...")
            qemu_cmd = qemu_cmd.replace(
                "-netdev user",
                f"-drive file=test-binaries.ext4,format=raw,if=virtio,readonly=on \\\\\\n            -netdev user"
            )
            display.add_output("✅ Test binaries will be mounted as /dev/vdc")
        else:
            display.add_output("⚠️ No test binaries drive found, skipping mount")

        display.add_output("🚀 Launching QEMU with TDX support...")
        
        # Execute QEMU command
        result = remote_execute(config, qemu_cmd.strip(), timeout=30)
        
        if result.returncode != 0:
            error_msg = result.stderr or "QEMU failed to start"
            remote_execute(config, f'cd {vm_dir} && echo "$(date): ❌ QEMU start failed: {error_msg}" >> vm.log')
            raise Exception(f"QEMU failed to start: {error_msg}")

        # Wait a moment for QEMU to fully start
        time.sleep(2)

        # Verify QEMU process is running
        pid_check = remote_execute(config, f"cd {vm_dir} && test -f vm.pid && cat vm.pid")
        if pid_check.returncode != 0:
            raise Exception("QEMU PID file not created")
        
        qemu_pid = pid_check.stdout.strip()
        
        # Verify process is actually running
        proc_check = remote_execute(config, f"kill -0 {qemu_pid} 2>/dev/null && echo 'running'")
        if "running" not in proc_check.stdout:
            raise Exception(f"QEMU process {qemu_pid} not running")

        remote_execute(config, f'cd {vm_dir} && echo "$(date): ✅ QEMU TDX VM started (PID: {qemu_pid})" >> vm.log')

        display.add_output(f"✅ QEMU TDX VM started (PID: {qemu_pid})")
        display.add_output(f"🌐 Guest IP: {TEST_VM_IP}")
        display.add_output(f"🔑 SSH: root@localhost:{QEMU_SSH_PORT}")
        display.add_output("💾 Code drive mounted as /dev/vda")
        display.add_output("🦀 Runtime libraries mounted as /dev/vdb")

        return True

    except Exception as e:
        display.add_output(f"❌ Failed to start QEMU TDX VM: {e}")
        # Log the error
        try:
            remote_execute(config, f'cd {vm_dir} && echo "$(date): ❌ Error: {e}" >> vm.log')
        except:
            pass  # Don't fail if logging fails
        return False


def create_code_volume(workspace, display):
    """Create code.ext4 using mke2fs directly from workspace"""
    config = load_config()
    display.set_current_step("code-image", "Creating code image")

    cmd = f"""
    cd {workspace} &&
    mkdir -p test-vm-instance &&
    mkdir -p test-vm-instance/guest-mount-files &&
    cp Cargo.toml test-vm-instance/guest-mount-files/ &&
    cp -r crates/ test-vm-instance/guest-mount-files/ &&
    rm -f test-vm-instance/code.ext4 &&
    mke2fs -d test-vm-instance/guest-mount-files/ -t ext4 test-vm-instance/code.ext4 30M
    """

    try:
        for line in remote_execute(config, cmd.strip(), streaming=True):
            if line is None:
                display.send_heartbeat()
            else:
                display.add_output(line)
        display.add_output("✅ Code image created at test-vm-instance/code.ext4")
        display.clear_current_step()
        return True
    except Exception as e:
        display.add_output(f"❌ Failed to create code image: {e}")
        display.clear_current_step()
        return False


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
    """Show simplified VM status with drives and logs"""
    config = load_config()
    workspace = config["paths"]["workspace"]
    vm_dir = f"{workspace}/test-vm-instance"

    # Basic VM status
    cmd = f"""
    cd {vm_dir} 2>/dev/null || {{ echo "❌ VM instance not found"; exit 1; }}
    
    if [ -f vm.pid ]; then
        PID=$(cat vm.pid)
        if kill -0 $PID 2>/dev/null; then
            UPTIME=$(ps -o etime= -p $PID | tr -d ' ')
            MEM=$(ps -o rss= -p $PID | tr -d ' ')
            echo "🟢 VM Running - PID: $PID, Uptime: $UPTIME, Memory: ${{MEM}}KB"
        else
            echo "🔴 VM Dead (PID $PID stale)"
        fi
    else
        echo "⚫ VM Stopped (no PID file)"
    fi
    """

    try:
        result = remote_execute(config, cmd)
        click.echo(result.stdout.strip())
    except Exception as e:
        click.echo(f"❌ Failed to check basic status: {e}")
        return

    # QEMU status and drives
    show_qemu_status(config, vm_dir)

    # VM logs (last 20 lines, unfiltered)
    show_vm_logs(config, vm_dir)


def show_qemu_status(config, vm_dir):
    """Show QEMU status and configured drives"""
    click.echo("\n🚀 QEMU TDX VM:")

    # Check monitor socket
    monitor_cmd = "test -S /tmp/qemu-monitor.sock && echo 'exists' || echo 'missing'"
    try:
        result = remote_execute(config, monitor_cmd)
        if "exists" in result.stdout:
            click.echo("  ✅ Monitor socket available")
        else:
            click.echo("  ❌ Monitor socket not found")
    except Exception as e:
        click.echo(f"  ❌ Failed to check monitor: {e}")

    # Show configured drives
    click.echo("\n💾 Configured Drives:")
    
    drives = [
        ("code", "code.ext4", "rw", "Code workspace"),
        ("runtime", "cargo-toolchain.ext4", "ro", "Rust toolchain"),
        ("tests", "test-binaries.ext4", "ro", "Test binaries")
    ]
    
    for drive_id, filename, mode, description in drives:
        path = f"{vm_dir}/{filename}"
        size_cmd = f"[ -f '{path}' ] && numfmt --to=iec $(wc -c < '{path}') || echo 'missing'"
        try:
            size_result = remote_execute(config, size_cmd)
            size = size_result.stdout.strip()
        except:
            size = "unknown"
        
        status = "✅" if size != "missing" else "❌"
        click.echo(f"  {status} {drive_id}: {size} ({mode}) - {description}")
        if size != "missing":
            click.echo(f"     {path}")

    # Show network configuration
    click.echo(f"\n🌐 Network Configuration:")
    click.echo(f"  ✅ Type: QEMU User Networking")
    click.echo(f"  ✅ Guest IP: {TEST_VM_IP}")
    click.echo(f"  ✅ SSH Access: localhost:{QEMU_SSH_PORT}")
    
    # Test SSH connectivity
    ssh_test_cmd = f"timeout 2 ssh -o ConnectTimeout=1 -o StrictHostKeyChecking=no -p {QEMU_SSH_PORT} root@localhost 'echo connected' 2>/dev/null || echo 'failed'"
    try:
        ssh_result = remote_execute(config, ssh_test_cmd)
        if "connected" in ssh_result.stdout:
            click.echo("  ✅ SSH: Responding")
        else:
            click.echo("  ❌ SSH: Not responding")
    except:
        click.echo("  ❌ SSH: Test failed")


def show_vm_logs(config, vm_dir):
    """Show last 20 lines of VM logs (unfiltered)"""
    click.echo("\n📋 VM Logs (last 20 lines):")

    log_cmd = f"""
    cd {vm_dir} 2>/dev/null || exit 1
    if [ -f vm.log ]; then
        tail -20 vm.log
    else
        echo "No vm.log file found"
    fi
    """

    try:
        result = remote_execute(config, log_cmd)
        if result.stdout.strip():
            for line in result.stdout.strip().split("\n"):
                click.echo(f"  {line}")
        else:
            click.echo("  (empty log)")
    except Exception as e:
        click.echo(f"  ❌ Failed to read logs: {e}")


@vm.command()
def kill():
    """Force kill VM and cleanup orphaned processes"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    cmd = f"""
    echo "🔪 QEMU VM kill..."
    cd {workspace} 2>/dev/null || {{ echo "❌ Workspace not found"; exit 1; }}
    

    if [ -d test-vm-instance ] && [ -f test-vm-instance/vm.pid ]; then
        PID=$(cat test-vm-instance/vm.pid)
        if kill -0 $PID 2>/dev/null; then
            echo "🔪 Killing QEMU VM (PID $PID)..."
            kill -TERM $PID
            sleep 3
            if kill -0 $PID 2>/dev/null; then
                kill -9 $PID
            fi
            rm -f test-vm-instance/vm.pid
            echo "✅ QEMU VM killed"
        else
            echo "⚫ VM already dead (removing stale PID)"
            rm -f test-vm-instance/vm.pid
        fi
    else
        echo "⚫ No VM PID file found"
    fi
    

    echo "🧹 Cleaning up orphaned QEMU processes..."
    ALL_QEMU_PIDS=$(pgrep -f qemu-system-x86_64 2>/dev/null || true)
    
    if [ -n "$ALL_QEMU_PIDS" ]; then
        for pid in $ALL_QEMU_PIDS; do
            echo "🗑️  Killing orphaned QEMU process (PID $pid)"
            kill -9 $pid 2>/dev/null || true
        done
        echo "✅ Orphaned QEMU processes cleaned up"
    else
        echo "✅ No QEMU processes found"
    fi
    
    echo "🧹 Cleaning up QEMU sockets..."
    rm -f /tmp/qemu-monitor.sock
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
    echo "🧹 QEMU VM cleanup..."
    cd {workspace} 2>/dev/null || {{ echo "❌ Workspace not found"; exit 1; }}
    

    if [ -d test-vm-instance ] && [ -f test-vm-instance/vm.pid ]; then
        PID=$(cat test-vm-instance/vm.pid)
        if kill -0 $PID 2>/dev/null; then
            echo "🔪 Stopping active QEMU VM (PID $PID)..."
            kill -TERM $PID
            sleep 3
            kill -9 $PID 2>/dev/null || true
        fi
        rm -f test-vm-instance/vm.pid
    fi
    

    echo "🔥 Killing all QEMU processes..."
    pkill -f qemu-system-x86_64 2>/dev/null || true
    sleep 2
    

    pgrep -f qemu-system-x86_64 | xargs -r kill -9 2>/dev/null || true
    

    echo "🧹 Cleaning up QEMU sockets..."
    rm -f /tmp/qemu-monitor.sock
    

    echo "📁 Cleaning up VM files..."
    rm -rf test-vm-instance/
    rm -f test-vm
    

    REMAINING=$(pgrep -f qemu-system-x86_64 2>/dev/null | wc -l)
    if [ "$REMAINING" -eq 0 ]; then
        echo "✅ All QEMU processes cleaned up"
    else
        echo "⚠️  $REMAINING QEMU processes still running"
    fi
    
    SOCKETS=$(ls /tmp/qemu-monitor.sock 2>/dev/null | wc -l)
    if [ "$SOCKETS" -eq 0 ]; then
        echo "✅ All QEMU sockets cleaned up"
    else
        echo "⚠️  $SOCKETS QEMU sockets remain"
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
            display.add_output(error_msg)
        else:
            click.echo(error_msg)
        return False


@vm.command()
def cleanup():
    """cleanup of VM resources, processes, and sockets"""
    cleanup_vm_resources()


@vm.command()
def diagnose():
    """Diagnostic for QEMU TDX issues"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    click.echo("🔍 QEMU TDX DIAGNOSTIC")

    # Process status
    try:
        result = remote_execute(
            config,
            """
        pgrep -f qemu-system-x86_64 >/dev/null && echo "✅ QEMU running" || echo "❌ No QEMU processes"
        for pid in $(pgrep -f qemu-system-x86_64 2>/dev/null); do
            echo "PID $pid: $(ps -o pid,rss,etime,cmd -p $pid --no-headers)"
        done
        """,
        )
        click.echo(result.stdout)
    except Exception as e:
        click.echo(f"❌ Process check failed: {e}")

    # Monitor socket connectivity
    try:
        result = remote_execute(
            config,
            """
        if [ -S /tmp/qemu-monitor.sock ]; then
            echo "✅ QEMU monitor socket exists"
            # Test basic monitor command
            echo "info status" | socat - UNIX-CONNECT:/tmp/qemu-monitor.sock 2>/dev/null | head -1 || echo "❌ Monitor not responding"
        else
            echo "❌ No QEMU monitor socket found"
        fi
        """,
        )
        click.echo(result.stdout)
    except Exception as e:
        click.echo(f"❌ Monitor test failed: {e}")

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

    # Network and SSH
    try:
        result = remote_execute(
            config,
            f"""
        echo "🌐 Testing SSH connectivity..."
        timeout 3 ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {QEMU_SSH_PORT} root@localhost 'echo SSH_OK' 2>/dev/null && echo "✅ SSH responding" || echo "❌ SSH not responding"
        
        echo "🔍 Checking port forwarding..."
        netstat -tlnp 2>/dev/null | grep :{QEMU_SSH_PORT} && echo "✅ Port {QEMU_SSH_PORT} listening" || echo "❌ Port {QEMU_SSH_PORT} not listening"
        """,
        )
        click.echo(result.stdout)
    except Exception as e:
        click.echo(f"❌ Network check failed: {e}")

    # TDX support check
    try:
        result = remote_execute(
            config,
            """
        echo "🔍 Checking TDX support..."
        grep -i tdx /proc/cpuinfo >/dev/null && echo "✅ CPU has TDX features" || echo "❌ No TDX CPU features"
        lsmod | grep -i tdx >/dev/null && echo "✅ TDX kernel modules loaded" || echo "❌ No TDX kernel modules"
        """,
        )
        click.echo(result.stdout)
    except Exception as e:
        click.echo(f"❌ TDX check failed: {e}")
