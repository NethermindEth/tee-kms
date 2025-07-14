"""Main CLI interface for Guardian"""

import click
import subprocess
import tempfile
import os
from .setup import GuardianSetup
from .config import GuardianConfig
from .connection_manager import get_connection_manager


@click.group()
def cli():
    """Guardian - TDX Development CLI"""
    pass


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


@cli.command()
@click.argument("command", nargs=-1, required=True)
def exec(command):
    """Execute command on remote server"""
    config_manager = GuardianConfig()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    conn_manager = get_connection_manager(config_manager.get())
    cmd_str = " ".join(command)
    stdout, stderr = conn_manager.execute_command(cmd_str)

    if stdout:
        click.echo(stdout)
    if stderr:
        click.echo(stderr, err=True)


@cli.command()
@click.argument("vm_name")
@click.argument("command", nargs=-1)
def ssh(vm_name, command):
    """Open SSH session to persistent VM or execute command"""
    config_manager = GuardianConfig()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    # Check if VM exists and is running
    vm_check_cmd = f"""
    cd {workspace}/vms/{vm_name} 2>/dev/null || {{ echo "VM not found"; exit 1; }}
    if [ ! -f firecracker.pid ] || ! kill -0 $(cat firecracker.pid) 2>/dev/null; then
        echo "VM not running"
        exit 1
    fi
    cat vm_ip.txt 2>/dev/null || echo "192.168.100.50"
    """

    stdout, stderr = conn_manager.execute_command(vm_check_cmd)
    if stderr or "not found" in stdout or "not running" in stdout:
        click.echo(f"❌ VM {vm_name} is not running. Start it with: guardian vm start --vm-id {vm_name}")
        return

    vm_ip = stdout.strip()

    if command:
        # Execute single command
        cmd_str = " ".join(command)
        ssh_cmd = f"""
        cd {workspace}/vms/{vm_name} &&
        ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no -i vm_key guardian@{vm_ip} "{cmd_str}"
        """

        try:
            for line in conn_manager.execute_command_streaming(ssh_cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Command failed: {e}")
    else:
        # Interactive SSH session
        ssh_cmd = f"ssh -o StrictHostKeyChecking=no -i {workspace}/vms/{vm_name}/vm_key guardian@{vm_ip}"

        try:
            import subprocess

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


# VM Commands
@cli.group()
def vm():
    """VM management"""
    pass


@vm.command()
@click.option("--vm-id", required=True)
def status(vm_id):
    """Check VM status and health"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    cmd = f"""
    cd {workspace}/vms/{vm_id} 2>/dev/null || {{ echo "❌ VM {vm_id} not found"; exit 1; }}
    
    echo "VM Status for {vm_id}:"
    echo "====================="
    
    if [ -f firecracker.pid ] && kill -0 $(cat firecracker.pid) 2>/dev/null; then
        echo "🔥 Firecracker: Running (PID: $(cat firecracker.pid))"
        
        if [ -f vm_ip.txt ]; then
            vm_ip=$(cat vm_ip.txt)
            echo "🌐 Network: $vm_ip"
            
            if ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -i vm_key guardian@$vm_ip "uptime" 2>/dev/null; then
                echo "✅ SSH: Connected"
                echo "📊 VM Uptime: $(ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -i vm_key guardian@$vm_ip "uptime" 2>/dev/null)"
                echo "💾 Disk Usage: $(ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -i vm_key guardian@$vm_ip "df -h /" 2>/dev/null | tail -1)"
                echo "🧠 Memory: $(ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -i vm_key guardian@$vm_ip "free -h" 2>/dev/null | grep Mem)"
            else
                echo "❌ SSH: Not responding"
            fi
        else
            echo "⚠️  Network: IP not assigned"
        fi
    else
        echo "❌ Firecracker: Not running"
    fi
    
    if [ -f firecracker.log ]; then
        echo ""
        echo "📝 Recent logs:"
        tail -5 firecracker.log
    fi
    """

    stdout, stderr = conn_manager.execute_command(cmd)
    click.echo(stdout)


@vm.command()
@click.option("--vm-id", required=True)
def restart(vm_id):
    """Restart VM"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    click.echo(f"🔄 Restarting VM {vm_id}...")

    # Stop VM first
    stop_cmd = f"""
    cd {workspace}/vms/{vm_id} &&
    if [ -f firecracker.pid ]; then
        if [ -f vm_ip.txt ]; then
            VM_IP=$(cat vm_ip.txt)
            ssh -o ConnectTimeout=5 -o StrictHostKeyChecking=no -i vm_key guardian@$VM_IP "sudo shutdown -h now" 2>/dev/null || true
            sleep 5
        fi
        kill $(cat firecracker.pid) 2>/dev/null || true
        rm -f firecracker.pid vm_ip.txt
    fi
    """

    conn_manager.execute_command(stop_cmd)

    # Start VM again
    start_cmd = f"""
    cd {workspace}/vms/{vm_id} &&
    firecracker --config-file vm-config.json > firecracker.log 2>&1 &
    echo $! > firecracker.pid &&
    
    echo "Waiting for VM to boot..." &&
    sleep 10 &&
    
    for i in {{1..30}}; do
        if ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -i vm_key guardian@192.168.100.50 "echo 'VM Ready'" 2>/dev/null; then
            echo "192.168.100.50" > vm_ip.txt
            echo "✅ VM {vm_id} restarted successfully"
            break
        fi
        sleep 2
    done
    """

    try:
        for line in conn_manager.execute_command_streaming(start_cmd):
            click.echo(line)
    except Exception as e:
        click.echo(f"❌ Failed to restart VM: {e}")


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

            # Stage all changes temporarily to include uncommitted changes
            subprocess.run(["git", "add", "."], check=True)

            # Create bundle with current state (including staged changes)
            result = subprocess.run(
                ["git", "bundle", "create", bundle_path, "HEAD", "master"], capture_output=True, text=True
            )

            # Reset staging area to original state
            subprocess.run(["git", "reset"], check=True)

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
            git fetch /tmp/current.bundle master:temp-master &&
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

            click.echo("✅ Code synced to remote")
            return True

    except subprocess.CalledProcessError as e:
        click.echo(f"❌ Git operation failed: {e}")
        return False
    except Exception as e:
        click.echo(f"❌ Sync failed: {e}")
        return False


def sync_to_vm(vm_name):
    """Sync code to persistent VM via SSH"""
    config_manager = GuardianConfig()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    # First sync to remote host
    if not sync_current_state():
        return False

    # Then sync from remote host to VM
    sync_cmd = f"""
    cd {workspace}/vms/{vm_name} 2>/dev/null || {{ echo "VM not found"; exit 1; }}
    
    if [ ! -f firecracker.pid ] || ! kill -0 $(cat firecracker.pid) 2>/dev/null; then
        echo "VM not running"
        exit 1
    fi
    
    vm_ip=$(cat vm_ip.txt 2>/dev/null || echo "192.168.100.50")
    
    # Sync workspace to VM
    rsync -avz --delete \
        --exclude target/ \
        --exclude .git/ \
        --exclude persistent-vm/ \
        --exclude vms/ \
        -e "ssh -o StrictHostKeyChecking=no -i vm_key" \
        {workspace}/ guardian@$vm_ip:/workspace/
    """

    try:
        stdout, stderr = conn_manager.execute_command(sync_cmd)
        if stderr and "error" in stderr.lower():
            click.echo(f"❌ Failed to sync to VM: {stderr}")
            return False
        click.echo("✅ Code synced to VM")
        return True
    except Exception as e:
        click.echo(f"❌ VM sync failed: {e}")
        return False


# Add sync command
@cli.command()
@click.option("--vm", help="Sync to specific VM")
@click.option("--watch", is_flag=True, help="Watch for changes and sync continuously")
def sync(vm, watch):
    """Sync code to remote and optionally to VM"""
    if vm:
        if not sync_to_vm(vm):
            return
    else:
        if not sync_current_state():
            return

    if watch:
        click.echo("👀 Watching for changes... (Ctrl+C to stop)")
        import time

        try:
            while True:
                time.sleep(5)
                if vm:
                    sync_to_vm(vm)
                else:
                    sync_current_state()
        except KeyboardInterrupt:
            click.echo("\n✅ Stopped watching")


@vm.command()
@click.option("--vm-id", required=True)
@click.option("--memory", default=2048)
@click.option("--vcpus", default=2)
def start(vm_id, memory, vcpus):
    """Start persistent TDX VM with SSH access"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    click.echo(f"🚀 Starting persistent TDX VM: {vm_id}")

    # Build persistent VM image if needed
    build_cmd = f"""
    cd {workspace} &&
    if [ ! -f persistent-vm/vmlinux ]; then
        echo "Building persistent VM image..." &&
        /nix/var/nix/profiles/default/bin/nix-build nix/persistent-vm.nix -o persistent-vm
    fi
    """

    stdout, stderr = conn_manager.execute_command(build_cmd)
    if stderr and "error" in stderr.lower():
        click.echo(f"❌ Failed to build VM image: {stderr}")
        return

    # Set up VM directory and networking
    setup_cmd = f"""
    mkdir -p {workspace}/vms/{vm_id} &&
    cd {workspace}/vms/{vm_id} &&
    
    # Copy VM files
    cp {workspace}/persistent-vm/vmlinux . &&
    cp {workspace}/persistent-vm/initramfs.gz . &&
    cp {workspace}/persistent-vm/rootfs.img . &&
    cp {workspace}/persistent-vm/vm-config.json . &&
    
    # Generate SSH key for VM
    if [ ! -f vm_key ]; then
        ssh-keygen -t rsa -b 2048 -f vm_key -N "" -C "guardian-vm-{vm_id}"
    fi &&
    
    # Set up TAP interface
    sudo ip tuntap add tap0 mode tap 2>/dev/null || true &&
    sudo ip addr add 192.168.100.1/24 dev tap0 2>/dev/null || true &&
    sudo ip link set tap0 up 2>/dev/null || true &&
    
    # Update VM config with actual paths
    sed -i 's|"vmlinux"|"'$(pwd)'/vmlinux"|g' vm-config.json &&
    sed -i 's|"initramfs.gz"|"'$(pwd)'/initramfs.gz"|g' vm-config.json &&
    sed -i 's|"rootfs.img"|"'$(pwd)'/rootfs.img"|g' vm-config.json &&
    sed -i 's|"mem_size_mib": 2048|"mem_size_mib": {memory}|g' vm-config.json &&
    sed -i 's|"vcpu_count": 2|"vcpu_count": {vcpus}|g' vm-config.json
    """

    stdout, stderr = conn_manager.execute_command(setup_cmd)
    if stderr and "error" in stderr.lower():
        click.echo(f"❌ Failed to setup VM: {stderr}")
        return

    # Start Firecracker VM
    start_cmd = f"""
    cd {workspace}/vms/{vm_id} &&
    
    # Start Firecracker with config
    firecracker --config-file vm-config.json > firecracker.log 2>&1 &
    echo $! > firecracker.pid &&
    
    # Wait for VM to boot and SSH to be ready
    echo "Waiting for VM to boot..." &&
    sleep 10 &&
    
    # Test SSH connectivity
    for i in {{1..30}}; do
        if ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -i vm_key guardian@192.168.100.50 "echo 'VM Ready'" 2>/dev/null; then
            echo "192.168.100.50" > vm_ip.txt
            echo "✅ VM {vm_id} started and SSH ready"
            break
        fi
        sleep 2
    done
    """

    try:
        for line in conn_manager.execute_command_streaming(start_cmd):
            click.echo(line)
    except Exception as e:
        click.echo(f"❌ Failed to start VM: {e}")


@vm.command()
@click.option("--vm-id", required=True)
def stop(vm_id):
    """Stop persistent VM"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    cmd = f"""
    cd {workspace}/vms/{vm_id} &&
    if [ -f firecracker.pid ]; then
        # Graceful shutdown via SSH first
        if [ -f vm_ip.txt ]; then
            VM_IP=$(cat vm_ip.txt)
            ssh -o ConnectTimeout=5 -o StrictHostKeyChecking=no -i vm_key guardian@$VM_IP "sudo shutdown -h now" 2>/dev/null || true
            sleep 5
        fi
        
        # Force kill Firecracker if still running
        kill $(cat firecracker.pid) 2>/dev/null || true
        rm -f firecracker.pid vm_ip.txt
        echo "✅ VM {vm_id} stopped"
    else
        echo "❌ VM {vm_id} not running"
    fi
    """

    stdout, stderr = conn_manager.execute_command(cmd)
    click.echo(stdout)


@vm.command(name="list")
def list_vms():
    """List VMs and their status"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    cmd = f"""
    cd {workspace}/vms 2>/dev/null || {{ echo "No VMs directory"; exit 0; }}
    
    echo "VM Status:"
    echo "=========="
    
    for vm_dir in */; do
        if [ -d "$vm_dir" ]; then
            vm_name=$(basename "$vm_dir")
            cd "$vm_dir"
            
            if [ -f firecracker.pid ] && kill -0 $(cat firecracker.pid) 2>/dev/null; then
                if [ -f vm_ip.txt ]; then
                    vm_ip=$(cat vm_ip.txt)
                    if ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -i vm_key guardian@$vm_ip "echo 'SSH OK'" 2>/dev/null >/dev/null; then
                        echo "✅ $vm_name - Running (SSH: $vm_ip)"
                    else
                        echo "⚠️  $vm_name - Running (SSH: Not Ready)"
                    fi
                else
                    echo "🔄 $vm_name - Starting"
                fi
            else
                echo "❌ $vm_name - Stopped"
            fi
            cd ..
        fi
    done
    """

    stdout, stderr = conn_manager.execute_command(cmd)
    click.echo(stdout)


# Test Commands
@cli.group()
def test():
    """Test execution"""
    pass


@test.command()
@click.option("--vm", help="Run tests in specific persistent VM")
@click.option("--tdx", is_flag=True, help="Run tests inside TDX VM with hardware access")
def unit(vm, tdx):
    """Run Rust unit tests"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    if vm:
        # Run tests in persistent VM via SSH
        click.echo(f"🧪 Running unit tests in VM: {vm}")

        if not sync_to_vm(vm):
            return

        test_cmd = f"""
        cd {workspace}/vms/{vm} &&
        vm_ip=$(cat vm_ip.txt 2>/dev/null || echo "192.168.100.50") &&
        ssh -o StrictHostKeyChecking=no -i vm_key guardian@$vm_ip "cd /workspace && cargo test --workspace"
        """

        try:
            for line in conn_manager.execute_command_streaming(test_cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Unit tests failed: {e}")

    elif tdx:
        # Legacy TDX ephemeral VM mode
        if not sync_current_state():
            return

        cmd = f"""
        cd {workspace} &&
        echo "Building TDX test image with current workspace..." &&
        /nix/var/nix/profiles/default/bin/nix-build nix/test-image.nix --arg workspacePath "$(pwd)" -o test-image &&
        echo "Starting TDX VM for unit tests..." &&
        VM_DIR=/tmp/tdx-test-$$ &&
        mkdir -p $VM_DIR &&
        cd $VM_DIR &&
        timeout 300 firecracker --no-api --config-file <(cat <<EOF
{{
  "boot-source": {{
    "kernel_image_path": "{workspace}/test-image/test-kernel",
    "initrd_path": "{workspace}/test-image/test-initramfs.gz",
    "boot_args": "console=ttyS0 reboot=k panic=1 pci=off"
  }},
  "drives": [],
  "machine-config": {{
    "vcpu_count": 2,
    "mem_size_mib": 1024
  }}
}}
EOF
) || echo "VM execution completed" &&
        echo "TDX VM test completed" &&
        rm -rf $VM_DIR
        """

        try:
            for line in conn_manager.execute_command_streaming(cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Unit tests failed: {e}")
    else:
        # Run tests normally on remote host
        if not sync_current_state():
            return

        cmd = f"cd {workspace} && /home/ubuntu/.cargo/bin/cargo test"

        try:
            for line in conn_manager.execute_command_streaming(cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Unit tests failed: {e}")


@test.command()
@click.option("--file", help="Specific test file to run")
@click.option("--vm", help="Run tests using specific persistent VM")
def integration(file, vm):
    """Run Python integration tests"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    if vm:
        # Run integration tests that use the persistent VM
        click.echo(f"🧪 Running integration tests with VM: {vm}")

        if not sync_current_state():
            return

        # Check if VM is running
        vm_check_cmd = f"""
        cd {workspace}/vms/{vm} &&
        if [ ! -f firecracker.pid ] || ! kill -0 $(cat firecracker.pid) 2>/dev/null; then
            echo "VM not running"
            exit 1
        fi
        echo "VM running"
        """

        stdout, stderr = conn_manager.execute_command(vm_check_cmd)
        if "not running" in stdout:
            click.echo(f"❌ VM {vm} is not running. Start it with: guardian vm start --vm-id {vm}")
            return

        # Set environment variable for tests to know which VM to use
        if file:
            cmd = f"cd {workspace} && GUARDIAN_TEST_VM={vm} python3 -m pytest tests/{file} -v"
        else:
            cmd = f"cd {workspace} && GUARDIAN_TEST_VM={vm} python3 -m pytest tests/ -v"
    else:
        # Run tests normally on remote host
        if not sync_current_state():
            return

        if file:
            cmd = f"cd {workspace} && python3 -m pytest tests/{file} -v"
        else:
            cmd = f"cd {workspace} && python3 -m pytest tests/ -v"

    try:
        for line in conn_manager.execute_command_streaming(cmd):
            click.echo(line)
    except Exception as e:
        click.echo(f"❌ Integration tests failed: {e}")


# Add command aliases for test compatibility
@cli.command(name="launch-vm")
@click.argument("vm_name")
def launch_vm(vm_name):
    """Launch VM (alias for vm start)"""
    from click.testing import CliRunner

    runner = CliRunner()
    result = runner.invoke(start, ["--vm-id", vm_name])
    click.echo(result.output)


@cli.command(name="stop-vm")
@click.argument("vm_name")
def stop_vm_alias(vm_name):
    """Stop VM (alias for vm stop)"""
    from click.testing import CliRunner

    runner = CliRunner()
    result = runner.invoke(stop, ["--vm-id", vm_name])
    click.echo(result.output)


# Log Commands
@cli.group()
def logs():
    """Log management"""
    pass


@logs.command()
@click.option("--vm-id", help="VM to show logs for")
@click.option("--follow", "-f", is_flag=True)
def show(vm_id, follow):
    """Show logs"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    if vm_id:
        log_path = f"{workspace}/vms/{vm_id}/firecracker.log"
    else:
        log_path = f"{workspace}/logs/guardian.log"

    if follow:
        try:
            for line in conn_manager.execute_command_streaming(f"tail -f {log_path}"):
                click.echo(line)
        except KeyboardInterrupt:
            pass
    else:
        stdout, stderr = conn_manager.execute_command(f"tail -50 {log_path}")
        click.echo(stdout)


if __name__ == "__main__":
    cli()
