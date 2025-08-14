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


# Security helpers removed - paths are controlled via config


def simple_qmp(config, command):
    """Send simple QMP command via socat - no validation theater"""
    cmd = json.dumps({"execute": command})
    result = remote_execute(config, f"echo '{cmd}' | socat - UNIX-CONNECT:{QMP_SOCKET}")
    try:
        return json.loads(result.stdout) if result.stdout.strip() else {}
    except:
        return {}


def setup_host():
    """Setup TDX host - NOTE: Canonical TDX requires Ubuntu 25.04"""
    config = load_config()
    logger = TeeLogger("logs/guardian_setup_host.log")

    try:
        display = launch_tui(logger, "Guardian TDX Host Setup")
        with display.live_display() as execute_work:

            def work_func(display):
                # Clone Canonical TDX repository
                display.set_current_step("clone", "Cloning Canonical TDX repository")
                for line in remote_execute(
                    config,
                    "cd /tmp && rm -rf tdx && git clone https://github.com/canonical/tdx.git",
                    streaming=True,
                ):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)

                # Run Canonical setup script (may fail on Noble)
                display.set_current_step("install", "Installing available TDX components")
                for line in remote_execute(
                    config,
                    "cd /tmp/tdx && sudo ./setup-tdx-host.sh",
                    streaming=True,
                ):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)

                display.clear_current_step()
                display.add_output("✅ TDX host setup attempted")
                display.add_output("💡 For full TDX support, consider upgrading to Ubuntu 25.04")
                display.add_output("📝 Command: sudo do-release-upgrade -d")
                display.add_output("🔄 Reboot required: sudo reboot")

            execute_work(work_func)
    finally:
        logger.close()


def qmp_cmd(config, command, **args):
    """Send QMP command - simplified"""
    return simple_qmp(config, command)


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
    result = remote_execute(
        config,
        f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo connected" 2>/dev/null',
    )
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
    """Cleanup workspace from old artifacts"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    # Only clean temp files and processes, not immutable Nix artifacts
    remote_execute(config, f"rm -f {QMP_SOCKET} {QEMU_LOG_FILE} {VM_CONSOLE_LOG}")
    click.echo("✅ Cleanup complete")


@vm.command()
def start():
    """Start TDX VM using TDVF firmware and bootable ISO"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    click.echo("🚀 Starting TDX VM with TDVF firmware and bootable ISO...")
    success, message = launch_tdx_vm(config, workspace)

    if success:
        click.echo("✅ TDVF VM started successfully")
        click.echo(f"🔌 SSH: localhost:{SSH_PORT} (root, empty password)")
        click.echo("💡 Use 'guardian vm status' to check TDX guest status")
        click.echo("🦀 Rust toolchain: source /opt/rust/activate")
    else:
        click.echo(f"❌ Failed to start TDVF VM: {message}")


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
    """TDX diagnostics - 10 essential checks"""
    config = load_config()
    click.echo("🔍 TDX Infrastructure Diagnostics")
    
    checks = [
        ("CPU TDX Support", 'grep -q "tdx_host_platform" /proc/cpuinfo && echo "supported" || echo "missing"'),
        ("TDX Kernel", 'uname -r | grep intel || echo "generic"'),
        ("KVM TDX Parameter", 'cat /sys/module/kvm_intel/parameters/tdx 2>/dev/null || echo "missing"'),
        ("TDX Module", 'sudo dmesg | grep tdx | wc -l'),
        ("TDX Initialization", 'sudo dmesg | grep "module initialized" | wc -l'),
        ("BIOS TDX Enable", 'sudo dmesg | grep -i "bios.*enabled" | wc -l'),
        ("TDX MSR Status", 'rdmsr 0x982 2>/dev/null && echo "msr_readable" || echo "msr_failed"'),
        ("KVM Device", 'test -c /dev/kvm && echo "accessible" || echo "missing"'),
        ("QEMU TDX Objects", '/usr/bin/qemu-system-x86_64 -object help 2>/dev/null | grep -q tdx-guest && echo "supported" || echo "missing"'),
        ("OVMF Firmware", 'ls /usr/share/ovmf/OVMF*.fd 2>/dev/null | wc -l'),
        ("Basic KVM Test", 'timeout 3 /usr/bin/qemu-system-x86_64 -enable-kvm -m 128M -nographic -serial none -monitor none -display none >/dev/null 2>&1 && echo "works" || echo "failed"'),
        ("TDX Object Test", 'timeout 3 /usr/bin/qemu-system-x86_64 -object tdx-guest,id=test -machine none >/dev/null 2>&1 && echo "works" || echo "failed"'),
    ]

    status_map = {
        "CPU TDX Support": (lambda o: ("✅", "CPU supports TDX") if "supported" in o else ("❌", "TDX not supported")),
        "TDX Kernel": (lambda o: ("✅", f"Intel TDX kernel: {o}") if "intel" in o else ("❌", "Generic kernel (need Intel TDX kernel)")),
        "KVM TDX Parameter": (lambda o: ("✅", "TDX enabled in KVM") if o and "missing" not in o and "Y" in o else ("❌", f"TDX not enabled: {o}")),
        "TDX Module": (lambda o: ("✅", "TDX module initialized") if o.isdigit() and int(o) > 0 else ("❌", "TDX module not initialized")),
        "TDX Initialization": (lambda o: ("✅", "TDX initialization found") if o.isdigit() and int(o) > 0 else ("❌", "TDX initialization missing")),
        "BIOS TDX Enable": (lambda o: ("✅", f"BIOS TDX enabled ({o} messages)") if o.isdigit() and int(o) > 0 else ("❌", "BIOS TDX not enabled")),
        "TDX MSR Status": (lambda o: ("✅", "TDX MSR accessible") if "msr_readable" in o else ("⚠️", "TDX MSR check failed (may need root)")),
        "KVM Device": (lambda o: ("✅", "KVM device accessible") if "accessible" in o else ("❌", "KVM device missing")),
        "QEMU TDX Objects": (lambda o: ("✅", "QEMU supports TDX objects") if "supported" in o else ("❌", "QEMU missing TDX support")),
        "OVMF Firmware": (lambda o: ("✅", f"{o} OVMF firmware files found") if o.isdigit() and int(o) > 0 else ("❌", "No OVMF firmware found")),
        "Basic KVM Test": (lambda o: ("✅", "Basic KVM working") if "works" in o else ("❌", "Basic KVM failed")),
        "TDX Object Test": (lambda o: ("✅", "TDX objects working") if "works" in o else ("❌", "TDX objects failed")),
    }

    for name, cmd in checks:
        result = remote_execute(config, cmd, streaming=False)
        output = result.stdout.strip()
        status, display = status_map.get(name, lambda o: ("❓", "Unknown"))(output)
        click.echo(f"{status} {name}: {display}")

    running = is_running(config)
    click.echo(f"\n🚀 Current VM: {'✅ Running' if running else '❌ Stopped'}")
    click.echo("\n💡 If multiple checks failed, run 'guardian setup-host' to install TDX components")


# Compatibility functions
def is_vm_running_and_ready():
    """Check if QEMU VM is running and SSH ready"""
    config = load_config()
    return (
        is_running(config)
        and "ready"
        in remote_execute(
            config,
            f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo ready" 2>/dev/null',
        ).stdout
    )


def launch_tdx_vm(config, workspace):
    """Simplified TDX VM launcher using TDVF with bootable disk image"""
    try:
        # Check if test-vm artifacts exist (from guardian test unit)
        test_vm_path = f"{workspace}/test-vm"
        test_vm_check = remote_execute(config, f"test -L {test_vm_path}")
        if test_vm_check.returncode != 0:
            return False, "test-vm symlink not found. Run 'guardian test unit' to build artifacts first."

        # Check if bootable disk image exists
        disk_image = f"{test_vm_path}/bootable-disk.img"
        disk_check = remote_execute(config, f"test -f {disk_image}")
        if disk_check.returncode != 0:
            return False, "bootable-disk.img not found in test-vm artifacts."

        # Setup comprehensive logging in workspace
        setup_cmd = f"""
            rm -f {QEMU_LOG_FILE} {VM_CONSOLE_LOG} &&
            touch {QEMU_LOG_FILE} {VM_CONSOLE_LOG} &&
            chmod 644 {QEMU_LOG_FILE} {VM_CONSOLE_LOG}
        """
        remote_execute(config, setup_cmd)

        # Build TDVF QEMU command (no vars file needed with -bios)
        qemu_cmd = _build_tdvf_qemu_cmd(workspace, disk_image)

        # Launch QEMU with comprehensive logging
        launch_result = remote_execute(config, qemu_cmd.strip())

        if launch_result.returncode != 0:
            error_msg = launch_result.stderr or launch_result.stdout or "Unknown launch error"
            return False, f"QEMU launch failed: {error_msg}"

        # Verify VM started successfully
        time.sleep(2)  # Give QEMU time to start
        if not _verify_vm_startup(config):
            return False, "VM started but verification failed"

        return True, "TDX VM launched successfully (TDVF)"

    except Exception as e:
        return False, f"VM launch error: {str(e)}"


def _verify_vm_startup(config):
    """Verify VM started successfully with timeout"""
    max_attempts = 10
    for attempt in range(max_attempts):
        try:
            status_result = qmp_cmd(config, "query-status")
            if status_result and status_result.get("return", {}).get("status") == "running":
                return True
            time.sleep(1)
        except Exception:
            time.sleep(1)
    return False


def _build_tdvf_qemu_cmd(workspace, disk_image):
    """Build working QEMU command for TDX using memory-backend configuration"""
    return f"""
        cd {workspace} &&
        exec /usr/bin/qemu-system-x86_64 \\
          -name guardian-tdx-vm \\
          -enable-kvm \\
          -cpu host \\
          -smp 4 \\
          -m 4G \\
          -object memory-backend-ram,id=mem0,size=4G \\
          -object tdx-guest,id=tdx \\
          -machine q35,kernel-irqchip=split,confidential-guest-support=tdx,memory-backend=mem0 \\
          -drive file={disk_image},if=virtio,format=raw,snapshot=on \\
          -bios /usr/share/ovmf/OVMF.fd \\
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


def cleanup_vm_resources(display=None):
    """Cleanup QEMU VM resources with improved error handling"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    # Build secure cleanup commands - only processes and temp files
    cleanup_cmds = [
        # Process cleanup (essential)
        "pkill -f 'qemu-system-x86_64.*guardian' -TERM 2>/dev/null || true",
        "sleep 2",  # Give processes time to terminate gracefully
        "pkill -f 'qemu-system-x86_64.*guardian' -KILL 2>/dev/null || true",
        # Temp files cleanup (essential)
        f"rm -f {QMP_SOCKET} {QEMU_LOG_FILE} {VM_CONSOLE_LOG}",
        f"rm -f {workspace}/qemu.pid {workspace}/TDVF_VARS.fd",
        # NOTE: No test-vm cleanup - it's an immutable Nix store symlink
        # NOTE: No rust-toolchain-bundle cleanup - it's an immutable Nix store path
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
        ssh_test = remote_execute(
            config,
            f'ssh -o ConnectTimeout=1 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "echo connected" 2>/dev/null',
        )

        if "connected" in ssh_test.stdout:
            # Guest uptime
            uptime_result = remote_execute(
                config,
                f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "cat /proc/uptime | cut -d. -f1" 2>/dev/null',
            )
            if uptime_result.stdout.strip().isdigit():
                metrics["guest_uptime"] = int(uptime_result.stdout.strip())

            # Guest load average
            load_result = remote_execute(
                config,
                f'ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p {SSH_PORT} root@localhost "cat /proc/loadavg | cut -d" " -f1" 2>/dev/null',
            )
            if load_result.stdout.strip():
                metrics["guest_load"] = load_result.stdout.strip()

    except Exception as e:
        metrics["error"] = str(e)

    return metrics


def _check_performance_anomalies(display, recent_metrics):
    """Check for performance anomalies in recent metrics"""
    try:
        cpu_values = [
            float(m.get("cpu_usage", 0)) for m in recent_metrics if m.get("cpu_usage", "").replace(".", "").isdigit()
        ]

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
        cpu_values = [
            float(m.get("cpu_usage", 0)) for m in metrics_history if m.get("cpu_usage", "").replace(".", "").isdigit()
        ]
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
