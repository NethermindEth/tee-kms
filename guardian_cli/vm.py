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
    """List running QEMU VMs"""
    config = load_config()

    try:
        result = remote_execute(config, "pgrep -f qemu-system-x86_64")
        if result.returncode == 0:
            click.echo("🟢 QEMU VM Running")
            click.echo(f"🔑 SSH: localhost:{QEMU_SSH_PORT}")
        else:
            click.echo("⚫ No QEMU VMs running")
    except Exception as e:
        click.echo(f"❌ Failed to check VM status: {e}")


def is_vm_running_and_ready():
    """Check if QEMU VM is running and SSH ready"""
    config = load_config()

    try:
        # Check if QEMU is running
        result = remote_execute(config, "pgrep -f qemu-system-x86_64 >/dev/null")
        if result.returncode != 0:
            return False
        
        # Check SSH ready
        result = remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {QEMU_SSH_PORT} root@localhost "echo ready" 2>/dev/null')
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

    # Build VM from Nix
    if not build_vm("nix/test-vm.nix", display):
        return False

    # Create code image
    if not create_code_volume(workspace, display):
        return False

    # Setup VM files and start QEMU
    if display:
        display.set_current_step("setup", "Setting up QEMU TDX test VM")
    
    setup_cmd = f"""
    cd {workspace} &&
    mkdir -p test-vm-instance &&
    cd test-vm-instance &&
    
    # Kill existing QEMU
    pkill -f qemu-system-x86_64 2>/dev/null || true &&
    sleep 2 &&
    
    # Copy VM files from Nix build
    cp -L ../test-vm/vmlinux . &&
    cp -L ../test-vm/rootfs.img . &&
    cp -L ../rust-toolchain-bundle . &&
    chmod 644 vmlinux rootfs.img &&
    chmod -R 755 rust-toolchain-bundle &&
    echo "✅ VM files prepared"
    """

    try:
        # Setup files
        for line in remote_execute(config, setup_cmd.strip(), streaming=True):
            if line is None:
                if display: display.send_heartbeat()
            else:
                if display: display.add_output(line)

        # Start QEMU
        if not start_qemu_tdx_vm_remote(workspace, display):
            return False

        # Wait for SSH ready
        if display:
            display.add_output("⏳ Waiting for VM SSH...")

        ssh_ready_cmd = f"""
        for i in {{1..30}}; do
            if ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {QEMU_SSH_PORT} root@localhost "echo ready" 2>/dev/null; then
                echo "✅ VM ready"
                break
            fi
            [ $i -eq 30 ] && echo "❌ VM failed to start" && exit 1
            [ $((i % 5)) -eq 0 ] && echo "Waiting... ($i/30)"
            sleep 1
        done
        """

        for line in remote_execute(config, ssh_ready_cmd.strip(), streaming=True):
            if line is None:
                if display: display.send_heartbeat()
            else:
                if display: display.add_output(line)

        if display:
            display.add_output("✅ QEMU TDX VM ready")
        return True
    except Exception as e:
        if display:
            display.add_output(f"❌ VM setup failed: {e}")
            display.clear_current_step()
        return False

def start_qemu_tdx_vm_remote(workspace_dir, display):
    """Start QEMU TDX VM"""
    vm_dir = f"{workspace_dir}/test-vm-instance"
    config = load_config()

    display.add_output("🚀 Starting QEMU TDX VM...")

    # Kill any existing QEMU processes
    remote_execute(config, "pkill -f qemu-system-x86_64 2>/dev/null || true")
    time.sleep(1)

    # QEMU command with proper TDX configuration
    qemu_cmd = f"""
    cd {vm_dir} &&
    qemu-system-x86_64 \\
        -machine q35,kernel_irqchip=split,confidential-guest-support=tdx0 \\
        -object tdx-guest,id=tdx0 \\
        -cpu host,-kvm-steal-time \\
        -enable-kvm \\
        -m 4G \\
        -smp 2 \\
        -bios /usr/share/qemu/OVMF.fd \\
        -kernel vmlinux \\
        -initrd rootfs.img \\
        -append "console=ttyS0 root=/dev/ram0 rw quiet" \\
        -drive file=code.ext4,format=raw,if=virtio \\
        -virtfs local,path=rust-toolchain-bundle,mount_tag=rust,security_model=none,readonly=on \\
        -netdev user,id=net0,hostfwd=tcp::{QEMU_SSH_PORT}-:22 \\
        -device virtio-net-pci,netdev=net0 \\
        -daemonize \\
        >> vm.log 2>&1
    """

    try:
        result = remote_execute(config, qemu_cmd.strip(), timeout=30)
        
        if result.returncode != 0:
            error_msg = result.stderr or "QEMU failed to start"
            raise Exception(f"QEMU failed: {error_msg}")

        # Verify QEMU started
        time.sleep(2)
        result = remote_execute(config, "pgrep -f qemu-system-x86_64")
        if result.returncode != 0:
            raise Exception("QEMU process not running")

        display.add_output("✅ QEMU started")
        display.add_output(f"🔑 SSH: localhost:{QEMU_SSH_PORT}")
        return True

    except Exception as e:
        display.add_output(f"❌ QEMU start failed: {e}")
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
    """Show VM status"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    # Check if QEMU is running
    try:
        result = remote_execute(config, "pgrep -f qemu-system-x86_64")
        if result.returncode == 0:
            click.echo("🟢 QEMU VM Running")
            
            # Get process info
            result = remote_execute(config, "ps -o pid,rss,etime,cmd -C qemu-system-x86_64 --no-headers")
            if result.stdout.strip():
                click.echo(f"Process: {result.stdout.strip()}")
        else:
            click.echo("⚫ QEMU VM Stopped")
    except Exception as e:
        click.echo(f"❌ Failed to check status: {e}")
        return

    # Check SSH connectivity
    try:
        result = remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {QEMU_SSH_PORT} root@localhost "echo connected" 2>/dev/null')
        if "connected" in result.stdout:
            click.echo("✅ SSH: Connected")
        else:
            click.echo("❌ SSH: Not responding")
    except:
        click.echo("❌ SSH: Failed to test")

    # Check TDX support
    try:
        click.echo("\n🔒 TDX Support:")
        
        # CPU TDX support
        result = remote_execute(config, "grep -q tdx /proc/cpuinfo && echo 'yes' || echo 'no'")
        cpu_tdx = "yes" in result.stdout
        click.echo(f"{'✅' if cpu_tdx else '❌'} CPU: {'TDX supported' if cpu_tdx else 'No TDX support'}")
        
        # TDX kernel module
        result = remote_execute(config, "lsmod | grep -q tdx && echo 'yes' || echo 'no'")
        tdx_mod = "yes" in result.stdout
        click.echo(f"{'✅' if tdx_mod else '❌'} Kernel: {'TDX module loaded' if tdx_mod else 'TDX module not loaded'}")
        
        # QEMU TDX support
        result = remote_execute(config, "qemu-system-x86_64 -machine help 2>/dev/null | grep -q 'confidential-guest-support' && echo 'yes' || echo 'no'")
        qemu_tdx = "yes" in result.stdout
        click.echo(f"{'✅' if qemu_tdx else '❌'} QEMU: {'TDX support available' if qemu_tdx else 'No TDX support'}")
        
    except:
        click.echo("❌ TDX check failed")

    # Show logs if available
    try:
        result = remote_execute(config, f"cd {workspace}/test-vm-instance && tail -10 vm.log 2>/dev/null")
        if result.stdout.strip():
            click.echo("\n📋 Recent logs:")
            for line in result.stdout.strip().split("\n"):
                click.echo(f"  {line}")
    except:
        pass





@vm.command()
def kill():
    """Kill QEMU VM"""
    config = load_config()

    try:
        result = remote_execute(config, "pkill -f qemu-system-x86_64")
        if result.returncode == 0:
            click.echo("✅ QEMU VM killed")
        else:
            click.echo("⚫ No QEMU VM running")
    except Exception as e:
        click.echo(f"❌ Failed to kill VM: {e}")


def cleanup_vm_resources(display=None):
    """Cleanup QEMU VM resources"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    cmd = f"""
    echo "🧹 Cleaning up QEMU VM..."
    pkill -f qemu-system-x86_64 2>/dev/null || true
    sleep 2
    rm -rf {workspace}/test-vm-instance/
    rm -f {workspace}/test-vm
    echo "✅ Cleanup complete"
    """

    try:
        if display:
            for line in remote_execute(config, cmd.strip(), streaming=True):
                if line is None:
                    display.send_heartbeat()
                else:
                    display.add_output(line)
        else:
            result = remote_execute(config, cmd)
            click.echo(result.stdout)
        return True
    except Exception as e:
        error_msg = f"❌ Cleanup failed: {e}"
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
    """Simple QEMU diagnostics"""
    config = load_config()

    click.echo("🔍 QEMU Diagnostics")

    # Check if QEMU is running
    try:
        result = remote_execute(config, "pgrep -f qemu-system-x86_64 >/dev/null")
        if result.returncode == 0:
            click.echo("✅ QEMU running")
        else:
            click.echo("❌ QEMU not running")
    except Exception as e:
        click.echo(f"❌ QEMU check failed: {e}")

    # Check SSH connectivity
    try:
        result = remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {QEMU_SSH_PORT} root@localhost "echo OK" 2>/dev/null')
        if "OK" in result.stdout:
            click.echo("✅ SSH responding")
        else:
            click.echo("❌ SSH not responding")
    except Exception as e:
        click.echo(f"❌ SSH check failed: {e}")

    # Check TDX support
    try:
        result = remote_execute(config, "grep -q tdx /proc/cpuinfo && echo 'yes' || echo 'no'")
        if "yes" in result.stdout:
            click.echo("✅ TDX support available")
        else:
            click.echo("❌ No TDX support")
    except Exception as e:
        click.echo(f"❌ TDX check failed: {e}")
