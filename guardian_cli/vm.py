"""Minimal TDX setup using Canonical's official method"""

import click
import json
import re
import os
import time
from pathlib import Path
from .utils import remote_execute, load_config, TeeLogger, sync_current_state
from .textual_display import launch_tui

QMP_SOCKET = "/tmp/guardian-qmp.sock"
SSH_PORT = 2222
QEMU_LOG_FILE = "/tmp/guardian-qemu.log"
VM_CONSOLE_LOG = "/tmp/guardian-console.log"


# Security helpers
def sanitize_path(path_input):
    """Sanitize file paths to prevent traversal attacks"""
    if not path_input:
        return None
    # Remove any path traversal attempts
    clean_path = re.sub(r'\.\./', '', str(path_input))
    clean_path = re.sub(r'\.\.$', '', clean_path)
    # Only allow alphanumeric, dashes, underscores, dots, and forward slashes
    if not re.match(r'^[a-zA-Z0-9._/-]+$', clean_path):
        raise ValueError(f"Invalid path: {clean_path}")
    return clean_path


def safe_qmp_command(config, command, **args):
    """Send QMP command with proper JSON escaping and validation"""
    if not re.match(r'^[a-zA-Z0-9_-]+$', command):
        raise ValueError(f"Invalid QMP command: {command}")
    
    # Validate arguments
    safe_args = {}
    for key, value in args.items():
        if not re.match(r'^[a-zA-Z0-9_-]+$', key):
            raise ValueError(f"Invalid QMP argument name: {key}")
        if isinstance(value, str):
            # Escape any shell special characters in string values
            safe_args[key] = re.sub(r'[^a-zA-Z0-9._/-]', '', value)
        else:
            safe_args[key] = value
    
    cmd_obj = {"execute": command, "arguments": safe_args}
    # Use proper JSON serialization and escape for shell
    json_str = json.dumps(cmd_obj).replace("'", "'\\''")  # Escape single quotes
    
    result = remote_execute(config, f"echo '{json_str}' | socat - unix-connect:{QMP_SOCKET} 2>/dev/null")
    try:
        return json.loads(result.stdout)
    except (json.JSONDecodeError, AttributeError):
        return None


def setup_host():
    """Setup TDX host using Canonical's official method"""
    config = load_config()
    logger = TeeLogger("logs/guardian_setup_host.log")

    try:
        display = launch_tui(logger, "Guardian TDX Host Setup")
        with display.live_display() as execute_work:

            def work_func(display):
                # Clone Canonical TDX repository
                display.set_current_step("clone", "Cloning Canonical TDX repository")
                for line in remote_execute(config, """
                    cd /tmp && rm -rf tdx &&
                    git clone https://github.com/canonical/tdx.git
                """.strip(), streaming=True):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)

                # Run Canonical setup script
                display.set_current_step("install", "Installing TDX stack")
                for line in remote_execute(config, """
                    cd /tmp/tdx && sudo ./setup-tdx-host.sh
                """.strip(), streaming=True):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)

                display.clear_current_step()
                display.add_output("✅ TDX host setup complete!")
                display.add_output("🔄 Reboot required: sudo reboot")

            execute_work(work_func)
    finally:
        logger.close()


def qmp_cmd(config, command, **args):
    """Send QMP command (legacy wrapper for compatibility)"""
    return safe_qmp_command(config, command, **args)


def is_running(config):
    """Check if VM is running"""
    result = remote_execute(config, "pgrep -f 'qemu-system-x86_64.*guardian'")
    return result.returncode == 0 and result.stdout.strip() != ""


@click.group()
def vm():
    """VM management using QEMU native tools"""
    pass


@vm.command()
def list():
    """List VM instances"""
    config = load_config()
    if is_running(config):
        click.echo(f"🟢 guardian-tdx-vm - Running (SSH: localhost:{SSH_PORT})")
    else:
        click.echo("⚫ No VMs running")


@vm.command()
def status():
    """Show VM status"""
    config = load_config()
    if not is_running(config):
        click.echo("⚫ VM Status: Stopped")
        return

    click.echo("🟢 VM Status: Running")
    result = remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo connected" 2>/dev/null')
    ssh_status = "✅ Connected" if "connected" in result.stdout else "❌ Not responding"
    click.echo(f"🔑 SSH: {ssh_status}")


@vm.command()
@click.argument("vm_name", required=False, default="guardian-tdx-vm")
def kill(vm_name):
    """Kill QEMU VM via QMP"""
    config = load_config()
    
    # Check if VM is running first
    if not is_running(config):
        click.echo(f"⚫ No VM '{vm_name}' running")
        return
    
    # Send QMP quit command on remote host
    cmd_obj = {"execute": "quit"}
    json_str = json.dumps(cmd_obj)
    result = remote_execute(config, f"echo '{json_str}' | socat - unix-connect:{QMP_SOCKET}")
    
    if result.returncode == 0:
        click.echo(f"✅ VM '{vm_name}' shutdown command sent")
        # Give it a moment to shutdown
        import time
        time.sleep(2)
        if not is_running(config):
            click.echo(f"✅ VM '{vm_name}' stopped")
        else:
            click.echo(f"⚠️ VM '{vm_name}' shutdown command sent but still running")
    else:
        click.echo(f"❌ Failed to send shutdown command to VM '{vm_name}'")


@vm.command()
def cleanup():
    """Clean up VM resources"""
    config = load_config()
    workspace = config["paths"]["workspace"]
    remote_execute(config, f"pkill -f qemu-system-x86_64 2>/dev/null || true")
    remote_execute(config, f"rm -rf {workspace}/test-vm-instance/ {workspace}/test-vm {QMP_SOCKET}")
    click.echo("✅ Cleanup complete")


@vm.command()
def start_tdvf():
    """Start TDX VM using TDVF firmware and bootable ISO"""
    config = load_config()
    workspace = config["paths"]["workspace"]
    
    # Cleanup any existing VM
    cleanup_vm_resources()
    
    click.echo("🚀 Starting TDX VM with TDVF firmware and bootable ISO...")
    success, message = launch_tdx_vm(config, workspace, mode="tdvf-iso")
    
    if success:
        click.echo("✅ TDVF VM started successfully")
        click.echo(f"🔌 SSH: localhost:{SSH_PORT} (root, empty password)")
        click.echo("💡 Use 'guardian vm status' to check TDX guest status")
        click.echo("🦀 Rust toolchain: source /opt/rust/activate")
    else:
        click.echo(f"❌ Failed to start TDVF VM: {message}")

@vm.command()
def build_iso():
    """Build TDX bootable ISO"""
    config = load_config()
    workspace = config["paths"]["workspace"]
    
    click.echo("🏗️ Building TDX bootable ISO...")
    
    logger = TeeLogger("logs/guardian_build_iso.log")
    
    try:
        display = launch_tui(logger, "Building TDX Bootable ISO")
        
        def work_function(display):
            display.set_current_step("sync", "Syncing code to remote host")
            if not sync_current_state(display):
                display.add_output("❌ Failed to sync code")
                return False
            display.add_output("✓ Code synced successfully")

            display.set_current_step("build", "Building TDX bootable ISO")
            build_cmd = f"cd {workspace} && nix-build nix/tdx-bootable-iso.nix -o tdx-bootable.iso"
            try:
                for line in remote_execute(config, build_cmd, streaming=True):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)
                        
                display.clear_current_step()
                display.add_output("✅ TDX bootable ISO built successfully")
                display.add_output("📦 ISO available at: tdx-bootable.iso")
                return True
            except Exception as e:
                display.add_output(f"❌ ISO build failed: {e}")
                display.clear_current_step()
                return False

        result = None
        with display.live_display() as execute_work:
            result = execute_work(work_function)

        if result:
            click.echo("✅ TDX bootable ISO built successfully")
            click.echo("💡 Use 'guardian vm start-tdvf' to boot from the ISO")
        else:
            click.echo("❌ Failed to build TDX bootable ISO")

    finally:
        logger.close()


@vm.command()
@click.option("--follow", "-f", is_flag=True, help="Follow log output")  
@click.option("--lines", "-n", type=int, default=50, help="Number of lines")
def logs(follow, lines):
    """Show VM console logs"""
    config = load_config()
    
    if follow:
        remote_execute(config, f"tail -f {VM_CONSOLE_LOG}")
    else:
        result = remote_execute(config, f"tail -n {lines} {VM_CONSOLE_LOG}")
        click.echo(result.stdout)





@vm.command()
def diagnose():
    """TDX diagnostics"""
    config = load_config()
    
    click.echo("🔍 TDX Infrastructure Diagnostics")
    
    # TDX Kernel - Check both package and running kernel
    result = remote_execute(config, "dpkg -l | grep linux-image-intel | head -1 || echo 'Not installed'")
    kernel_installed = "linux-image-intel" in result.stdout
    
    # Check if currently running TDX kernel
    result = remote_execute(config, "uname -r")
    current_kernel = result.stdout.strip()
    running_tdx = "intel" in current_kernel
    
    if kernel_installed and running_tdx:
        kernel_status = "✅ Installed & Active"
        click.echo(f"\n🐧 TDX Kernel: {kernel_status}")
        click.echo(f"   Running: {current_kernel}")
        # Get package version
        result = remote_execute(config, "dpkg -l | grep linux-image-intel | head -1")
        if result.stdout:
            version = result.stdout.split()[2] if len(result.stdout.split()) > 2 else "unknown"
            click.echo(f"   Package: {version}")
    elif kernel_installed:
        click.echo(f"\n🐧 TDX Kernel: ⚠️ Installed but not active")
        click.echo(f"   Running: {current_kernel} (generic kernel)")
        click.echo("   💡 Reboot required to activate TDX kernel")
    else:
        click.echo(f"\n🐧 TDX Kernel: ❌ Not installed")
    
    # QEMU TDX Support - Check TDX-enabled version and q35 machine availability
    result = remote_execute(config, "qemu-system-x86_64 --version | grep tdx")
    qemu_tdx_version = "tdx" in result.stdout.lower()
    
    # Check if q35 machine type is available (required for TDX)
    result = remote_execute(config, "qemu-system-x86_64 -machine help | grep -E 'q35|pc-q35' | wc -l")
    q35_available = int(result.stdout.strip()) if result.stdout.strip().isdigit() else 0
    
    # Check if TDX can be enabled on q35 (some versions support this)
    result = remote_execute(config, "qemu-system-x86_64 -machine q35,help 2>/dev/null | grep -i tdx || echo 'no tdx param'")
    tdx_param_available = "tdx" in result.stdout.lower() and "no tdx param" not in result.stdout
    
    if qemu_tdx_version and q35_available > 0:
        click.echo(f"\n🔧 QEMU TDX: ✅ Available")
        result = remote_execute(config, "qemu-system-x86_64 --version | head -1")
        click.echo(f"   Version: {result.stdout.strip()}")
        click.echo(f"   Q35 machine types: {q35_available}")
        if tdx_param_available:
            click.echo(f"   TDX parameter: ✅ Supported")
        else:
            click.echo(f"   TDX parameter: ⚠️ Check manually")
    elif qemu_tdx_version:
        click.echo(f"\n🔧 QEMU TDX: ⚠️ TDX version but Q35 machine type missing")
    else:
        click.echo(f"\n🔧 QEMU TDX: ❌ Not available")
    
    # TDX Module Status - Check multiple indicators
    result = remote_execute(config, "dmesg | grep -i 'tdx.*initialized\\|tdx.*enabled' | head -1")
    module_dmesg = len(result.stdout.strip()) > 0
    
    result = remote_execute(config, "lsmod | grep kvm_intel")
    kvm_loaded = "kvm_intel" in result.stdout
    
    if module_dmesg:
        click.echo(f"\n🔒 TDX Module: ✅ Initialized")
        click.echo(f"   dmesg: {result.stdout.strip()}")
    elif kvm_loaded and running_tdx:
        click.echo(f"\n🔒 TDX Module: ✅ KVM loaded (TDX kernel active)")
    elif kvm_loaded:
        click.echo(f"\n🔒 TDX Module: ⚠️ KVM loaded but generic kernel")
    else:
        click.echo(f"\n🔒 TDX Module: ❌ Not initialized")
    
    # TDVF Firmware - Check OVMF package and actual firmware files
    result = remote_execute(config, "dpkg -l | grep ovmf")
    ovmf_installed = "ovmf" in result.stdout
    ovmf_tdx_version = "tdx" in result.stdout
    
    # Check actual firmware file locations (based on your system)
    tdvf_paths = [
        "/usr/share/qemu/tdvf/TDVF.fd",
        "/usr/share/ovmf/OVMF.tdx.fd", 
        "/usr/share/OVMF/OVMF_CODE_4M.fd",
        "/usr/share/ovmf/OVMF.fd"
    ]
    
    found_files = []
    for path in tdvf_paths:
        result = remote_execute(config, f"[ -f {path} ] && echo 'found' || echo 'missing'")
        if "found" in result.stdout:
            found_files.append(path)
    
    if ovmf_installed and found_files:
        click.echo(f"\n🔐 TDVF Firmware: ✅ Available")
        result = remote_execute(config, "dpkg -l | grep ovmf | head -1")
        if result.stdout:
            version = result.stdout.split()[2] if len(result.stdout.split()) > 2 else "unknown"
            click.echo(f"   Package: {version} {'(TDX)' if ovmf_tdx_version else ''}")
        click.echo(f"   Files found: {len(found_files)}")
        for path in found_files[:2]:  # Show first 2 paths
            click.echo(f"   - {path}")
        if len(found_files) > 2:
            click.echo(f"   - ... and {len(found_files)-2} more")
    elif ovmf_installed:
        click.echo(f"\n🔐 TDVF Firmware: ⚠️ OVMF package installed but firmware files not found")
        click.echo(f"   Expected locations checked: {len(tdvf_paths)}")
    else:
        click.echo(f"\n🔐 TDVF Firmware: ❌ Not found")
    
    # Current VM
    running = is_running(config)
    click.echo(f"\n🚀 Current VM: {'✅ Running' if running else '❌ Stopped'}")
    if running:
        result = remote_execute(config, f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "[ -c /dev/tdx_guest ] && echo yes || echo no" 2>/dev/null')
        if 'yes' in result.stdout:
            click.echo("   TDX Guest: ✅ Active")
        elif 'no' in result.stdout:
            click.echo("   TDX Guest: ❌ Inactive")
        else:
            click.echo("   TDX Guest: ❓ Cannot determine")
    
    # Overall status
    all_good = (kernel_installed and running_tdx and qemu_tdx_version and 
                q35_available > 0 and ovmf_installed and found_files)
    
    if all_good:
        click.echo("\n🎉 TDX infrastructure is fully operational!")
        click.echo("💡 Ready to launch TDX VMs using q35 machine type with TDX parameters")
    elif not kernel_installed or not qemu_tdx_version or not ovmf_installed:
        click.echo("\n💡 Run 'guardian setup-host' to install missing TDX components")
    elif not running_tdx:
        click.echo("\n💡 Reboot required to activate TDX kernel")
    else:
        click.echo("\n⚠️ TDX infrastructure partially configured")


# Compatibility functions
def is_vm_running_and_ready():
    """Check if QEMU VM is running and SSH ready"""
    config = load_config()
    return (
        is_running(config)
        and "ready" in remote_execute(
            config,
            f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo ready" 2>/dev/null',
        ).stdout
    )


def launch_tdx_vm(config, workspace, mode="test"):
    """Unified TDX VM launcher with comprehensive logging and monitoring"""
    # Input validation
    if mode not in ["test", "tdvf-disk", "tdvf-iso"]:
        return False, f"Invalid launch mode: {mode}"
    
    try:
        vm_instance_dir = sanitize_path(f"{workspace}/test-vm-instance")
        result = remote_execute(config, f"mkdir -p {vm_instance_dir}")
        if result.returncode != 0:
            return False, f"Failed to create VM directory: {result.stderr}"
        
        # Setup comprehensive logging
        log_setup_cmd = f"""
            rm -f {QEMU_LOG_FILE} {VM_CONSOLE_LOG} &&
            touch {QEMU_LOG_FILE} {VM_CONSOLE_LOG} &&
            chmod 644 {QEMU_LOG_FILE} {VM_CONSOLE_LOG}
        """
        remote_execute(config, log_setup_cmd)
        
        # Build secure QEMU command based on mode
        qemu_cmd = None
        
        if mode == "test":
            # Test mode: kernel + initrd from nix-built artifacts  
            qemu_cmd = _build_test_qemu_cmd(vm_instance_dir)
        elif mode == "tdvf-disk":
            # TDVF mode: boot from disk image
            vars_file = f"{vm_instance_dir}/TDVF_VARS.fd"
            vars_setup_result = remote_execute(config, 
                f"cp /usr/share/qemu/tdvf/TDVF_VARS.fd {vars_file} 2>/dev/null || cp /usr/share/OVMF/OVMF_VARS_4M.fd {vars_file}")
            if vars_setup_result.returncode != 0:
                return False, "Failed to setup TDVF firmware variables"
            qemu_cmd = _build_tdvf_disk_qemu_cmd(vm_instance_dir, vars_file)
        elif mode == "tdvf-iso":
            # TDVF ISO mode: boot from ISO
            iso_image = sanitize_path(f"{workspace}/tdx-bootable.iso")
            iso_check = remote_execute(config, f"test -f {iso_image}")
            if iso_check.returncode != 0:
                return False, "Bootable ISO not found. Run 'guardian vm build-iso' first."
            
            vars_file = f"{vm_instance_dir}/TDVF_VARS.fd"
            vars_setup = remote_execute(config, 
                f"cp /usr/share/qemu/tdvf/TDVF_VARS.fd {vars_file} 2>/dev/null || cp /usr/share/OVMF/OVMF_VARS_4M.fd {vars_file}")
            if vars_setup.returncode != 0:
                return False, "Failed to setup TDVF firmware variables"
                
            # Setup rust toolchain symlink
            remote_execute(config, 
                f"cd {vm_instance_dir} && ln -sf {sanitize_path(workspace)}/rust-toolchain-bundle rust-toolchain-bundle 2>/dev/null || true")
            
            qemu_cmd = _build_tdvf_iso_qemu_cmd(vm_instance_dir, vars_file, iso_image)
        
        if not qemu_cmd:
            return False, f"Failed to build QEMU command for mode: {mode}"
        
        # Launch QEMU with comprehensive logging
        launch_result = remote_execute(config, qemu_cmd.strip())
        
        if launch_result.returncode != 0:
            error_msg = launch_result.stderr or launch_result.stdout or "Unknown launch error"
            return False, f"QEMU launch failed: {error_msg}"
        
        # Verify VM started successfully
        time.sleep(2)  # Give QEMU time to start
        if not _verify_vm_startup(config):
            return False, "VM started but verification failed"
        
        return True, f"TDX VM launched successfully ({mode})"
        
    except Exception as e:
        return False, f"VM launch error: {str(e)}"


def _build_test_qemu_cmd(vm_instance_dir):
    """Build secure QEMU command for test mode"""
    return f"""
        cd {vm_instance_dir} &&
        exec qemu-system-x86_64 \\
          -name guardian-tdx-test \\
          -machine q35,confidential-guest-support=tdx0,kernel-irqchip=split \\
          -object tdx-guest,id=tdx0 \\
          -cpu host,-kvm-steal-time \\
          -enable-kvm \\
          -smp 4 \\
          -m 4G \\
          -kernel vmlinux \\
          -initrd rootfs.img \\
          -append "console=ttyS0 root=/dev/ram0 rw init=/init" \\
          -fsdev local,security_model=passthrough,id=rust,path=rust-toolchain-bundle \\
          -device virtio-9p-pci,id=rust,fsdev=rust,mount_tag=rust \\
          -netdev user,id=net0,hostfwd=tcp::{SSH_PORT}-:22 \\
          -device virtio-net-pci,netdev=net0 \\
          -chardev file,id=console,path={VM_CONSOLE_LOG} \\
          -device isa-serial,chardev=console \\
          -monitor unix:{QMP_SOCKET},server,nowait \\
          -pidfile qemu.pid \\
          -D {QEMU_LOG_FILE} \\
          -d guest_errors,unimp \\
          -nographic \\
          -daemonize
    """


def _build_tdvf_disk_qemu_cmd(vm_instance_dir, vars_file):
    """Build secure QEMU command for TDVF disk mode"""
    return f"""
        cd {vm_instance_dir} &&
        exec qemu-system-x86_64 \\
          -name guardian-tdx-vm \\
          -machine q35,confidential-guest-support=tdx0,kernel-irqchip=split \\
          -object tdx-guest,id=tdx0 \\
          -cpu host,-kvm-steal-time \\
          -enable-kvm \\
          -smp 4 \\
          -m 4G \\
          -drive if=pflash,format=raw,readonly=on,file=/usr/share/qemu/tdvf/TDVF.fd \\
          -drive if=pflash,format=raw,file={vars_file} \\
          -drive file=bootable-disk.img,format=raw,if=virtio \\
          -fsdev local,security_model=passthrough,id=rust,path=rust-toolchain-bundle \\
          -device virtio-9p-pci,id=rust,fsdev=rust,mount_tag=rust \\
          -netdev user,id=net0,hostfwd=tcp::{SSH_PORT}-:22 \\
          -device virtio-net-pci,netdev=net0 \\
          -chardev file,id=console,path={VM_CONSOLE_LOG} \\
          -device isa-serial,chardev=console \\
          -monitor unix:{QMP_SOCKET},server,nowait \\
          -pidfile qemu.pid \\
          -D {QEMU_LOG_FILE} \\
          -d guest_errors,unimp \\
          -nographic \\
          -daemonize
    """


def _build_tdvf_iso_qemu_cmd(vm_instance_dir, vars_file, iso_image):
    """Build secure QEMU command for TDVF ISO mode"""
    return f"""
        cd {vm_instance_dir} &&
        exec qemu-system-x86_64 \\
          -name guardian-tdx-vm-iso \\
          -machine q35,confidential-guest-support=tdx0,kernel-irqchip=split \\
          -object tdx-guest,id=tdx0 \\
          -cpu host,-kvm-steal-time \\
          -enable-kvm \\
          -smp 4 \\
          -m 4G \\
          -drive if=pflash,format=raw,readonly=on,file=/usr/share/qemu/tdvf/TDVF.fd \\
          -drive if=pflash,format=raw,file={vars_file} \\
          -cdrom {iso_image} \\
          -boot d \\
          -fsdev local,security_model=passthrough,id=rust,path=rust-toolchain-bundle \\
          -device virtio-9p-pci,id=rust,fsdev=rust,mount_tag=rust \\
          -netdev user,id=net0,hostfwd=tcp::{SSH_PORT}-:22 \\
          -device virtio-net-pci,netdev=net0 \\
          -chardev file,id=console,path={VM_CONSOLE_LOG} \\
          -device isa-serial,chardev=console \\
          -monitor unix:{QMP_SOCKET},server,nowait \\
          -pidfile qemu.pid \\
          -D {QEMU_LOG_FILE} \\
          -d guest_errors,unimp \\
          -nographic \\
          -daemonize
    """


def _verify_vm_startup(config):
    """Verify VM started successfully with timeout"""
    max_attempts = 10
    for attempt in range(max_attempts):
        try:
            status_result = safe_qmp_command(config, "query-status")
            if status_result and status_result.get("return", {}).get("status") == "running":
                return True
            time.sleep(1)
        except Exception:
            time.sleep(1)
    return False


def cleanup_vm_resources(display=None):
    """Cleanup QEMU VM resources with improved error handling"""
    config = load_config()
    workspace = sanitize_path(config["paths"]["workspace"])
    
    # Build secure cleanup commands
    cleanup_cmds = [
        "pkill -f 'qemu-system-x86_64.*guardian' -TERM 2>/dev/null || true",
        "sleep 2",  # Give processes time to terminate gracefully
        "pkill -f 'qemu-system-x86_64.*guardian' -KILL 2>/dev/null || true",
        f"rm -rf {workspace}/test-vm-instance/",
        f"[ -L {workspace}/test-vm ] && rm -f {workspace}/test-vm || ([ -d {workspace}/test-vm ] && chmod -R +w {workspace}/test-vm && rm -rf {workspace}/test-vm) || true",
        f"rm -f {QMP_SOCKET} {QEMU_LOG_FILE} {VM_CONSOLE_LOG}"
    ]
    
    cmd = " && ".join(cleanup_cmds)

    if display:
        display.add_output("🧹 Gracefully terminating QEMU processes...")
        result = remote_execute(config, cmd)
        if result.returncode == 0:
            display.add_output("✅ Cleanup complete")
        else:
            display.add_output("⚠️ Cleanup completed with warnings")
    else:
        result = remote_execute(config, cmd)
        if result.returncode == 0:
            click.echo("✅ Cleanup complete")
        else:
            click.echo("⚠️ Cleanup completed with warnings")
    return True


# Production-ready monitoring enhancements
@vm.command()
@click.option("--interval", "-i", type=int, default=5, help="Monitoring interval in seconds")
@click.option("--duration", "-d", type=int, default=60, help="Monitoring duration in seconds")
def monitor(interval, duration):
    """Advanced VM monitoring with metrics collection"""
    config = load_config()
    
    if not is_running(config):
        click.echo("⚫ No VM running to monitor")
        return
    
    logger = TeeLogger("logs/guardian_vm_monitor.log")
    
    try:
        display = launch_tui(logger, "Guardian VM Monitor")
        with display.live_display() as execute_work:
            
            def monitor_work(display):
                display.add_output(f"📊 Starting VM monitoring (interval: {interval}s, duration: {duration}s)")
                
                start_time = time.time()
                metrics_history = []
                
                while time.time() - start_time < duration:
                    try:
                        # Collect comprehensive metrics
                        metrics = _collect_vm_metrics(config)
                        metrics_history.append(metrics)
                        
                        # Display current metrics
                        display.add_output(f"⏰ {time.strftime('%H:%M:%S')} - VM Metrics:")
                        display.add_output(f"  CPU: {metrics.get('cpu_usage', 'N/A')}%")
                        display.add_output(f"  Memory: {metrics.get('memory_usage', 'N/A')} MB")
                        display.add_output(f"  Network TX: {metrics.get('network_tx', 'N/A')} bytes")
                        display.add_output(f"  Network RX: {metrics.get('network_rx', 'N/A')} bytes")
                        display.add_output(f"  VM Status: {metrics.get('vm_status', 'Unknown')}")
                        
                        # Check for anomalies
                        if len(metrics_history) > 3:
                            _check_performance_anomalies(display, metrics_history[-3:])
                        
                        # Wait for next interval
                        time.sleep(interval)
                        
                    except Exception as e:
                        display.add_output(f"⚠️ Monitoring error: {e}")
                        time.sleep(interval)
                
                # Generate summary
                display.add_output("📈 Monitoring Summary:")
                _generate_monitoring_summary(display, metrics_history)
                display.add_output("✅ Monitoring complete")
                    
            execute_work(monitor_work)
    finally:
        logger.close()


def _collect_vm_metrics(config):
    """Collect comprehensive VM performance metrics"""
    metrics = {}
    
    try:
        # QMP-based metrics
        qmp_info = safe_qmp_command(config, "query-status")
        if qmp_info and "return" in qmp_info:
            metrics["vm_status"] = qmp_info["return"].get("status", "unknown")
        
        # Host-level QEMU process metrics
        pid_result = remote_execute(config, "pgrep -f 'qemu-system-x86_64.*guardian' | head -1")
        if pid_result.stdout.strip().isdigit():
            pid = pid_result.stdout.strip()
            
            # CPU and memory usage
            ps_result = remote_execute(config, f"ps -p {pid} -o pcpu,pmem,vsz,rss --no-headers")
            if ps_result.stdout.strip():
                parts = ps_result.stdout.strip().split()
                if len(parts) >= 4:
                    metrics["cpu_usage"] = parts[0]
                    metrics["memory_percent"] = parts[1]
                    metrics["memory_virtual"] = parts[2]
                    metrics["memory_resident"] = parts[3]
            
            # Network statistics (if available)
            net_result = remote_execute(config, f"cat /proc/{pid}/net/dev 2>/dev/null | grep virtio || echo 'N/A'")
            if "N/A" not in net_result.stdout:
                # Parse network stats if available
                pass
        
        # Guest metrics (if SSH accessible)
        ssh_test = remote_execute(config, 
            f'ssh -o ConnectTimeout=1 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo connected" 2>/dev/null')
        
        if "connected" in ssh_test.stdout:
            # Guest uptime
            uptime_result = remote_execute(config, 
                f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "cat /proc/uptime | cut -d. -f1" 2>/dev/null')
            if uptime_result.stdout.strip().isdigit():
                metrics["guest_uptime"] = int(uptime_result.stdout.strip())
                
            # Guest load average  
            load_result = remote_execute(config, 
                f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "cat /proc/loadavg | cut -d\" \" -f1" 2>/dev/null')
            if load_result.stdout.strip():
                metrics["guest_load"] = load_result.stdout.strip()
    
    except Exception as e:
        metrics["error"] = str(e)
    
    return metrics


def _check_performance_anomalies(display, recent_metrics):
    """Check for performance anomalies in recent metrics"""
    try:
        cpu_values = [float(m.get("cpu_usage", 0)) for m in recent_metrics if m.get("cpu_usage", "").replace(".", "").isdigit()]
        
        if len(cpu_values) >= 3:
            avg_cpu = sum(cpu_values) / len(cpu_values)
            if avg_cpu > 90:
                display.add_output("⚠️ HIGH CPU: Sustained high CPU usage detected")
            elif avg_cpu < 5 and all(v < 5 for v in cpu_values):
                display.add_output("💤 LOW ACTIVITY: VM appears idle")
        
        # Check for status changes
        status_values = [m.get("vm_status") for m in recent_metrics]
        if len(set(status_values)) > 1:
            display.add_output(f"🔄 STATUS CHANGE: VM status changed: {' → '.join(status_values)}")
            
    except Exception:
        pass  # Ignore errors in anomaly detection


def _generate_monitoring_summary(display, metrics_history):
    """Generate a summary of the monitoring session"""
    if not metrics_history:
        display.add_output("  No metrics collected")
        return
    
    try:
        total_samples = len(metrics_history)
        display.add_output(f"  Total samples: {total_samples}")
        
        # CPU statistics
        cpu_values = [float(m.get("cpu_usage", 0)) for m in metrics_history if m.get("cpu_usage", "").replace(".", "").isdigit()]
        if cpu_values:
            avg_cpu = sum(cpu_values) / len(cpu_values)
            max_cpu = max(cpu_values)
            min_cpu = min(cpu_values)
            display.add_output(f"  CPU: avg={avg_cpu:.1f}%, max={max_cpu:.1f}%, min={min_cpu:.1f}%")
        
        # Status summary
        statuses = [m.get("vm_status", "unknown") for m in metrics_history]
        status_counts = {}
        for status in statuses:
            status_counts[status] = status_counts.get(status, 0) + 1
        
        display.add_output(f"  Status distribution: {dict(status_counts)}")
        
        # Uptime info
        uptimes = [m.get("guest_uptime", 0) for m in metrics_history if m.get("guest_uptime")]
        if uptimes:
            max_uptime = max(uptimes)
            display.add_output(f"  Guest uptime: {max_uptime}s")
        
    except Exception as e:
        display.add_output(f"  Summary generation error: {e}")
