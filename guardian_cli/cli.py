"""Main CLI interface for Guardian"""

import click
import subprocess
import tempfile
import os
from .setup import GuardianSetup
from .config import GuardianConfig
from .connection_manager import get_connection_manager

# Test VM constants
TEST_VM_NAME = "test-vm"
TEST_VM_IP = "192.168.100.50"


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


def sync_and_ensure_test_vm(vm_engine="qemu"):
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

    # Set up and start simplified TDX test VM
    setup_cmd = f"""
    cd {workspace} &&
    echo "📁 Using VM files from: $(readlink test-vm)"
    mkdir -p test-vm-instance &&
    cd test-vm-instance &&
    
    # Use nix result directly
    echo "📁 Setting up VM files..."
    ln -sf ../test-vm/* . 2>/dev/null || cp ../test-vm/* . &&
    
    # Kill existing VM if running (force restart for updates)
    if [ -f vm.pid ] && kill -0 $(cat vm.pid) 2>/dev/null; then
        echo "🔄 Stopping existing VM for restart..."
        kill $(cat vm.pid) || true
        sleep 2
        kill -9 $(cat vm.pid) 2>/dev/null || true
        rm -f vm.pid
    fi &&
    
    # Start TDX VM with selected engine
    if [ "{vm_engine}" = "firecracker" ] && command -v firecracker >/dev/null 2>&1; then
        echo "🔥 Starting TDX test VM with Firecracker..."
        ./launch-firecracker-vm.sh > vm.log 2>&1 &
        VM_PID=$!
        echo $VM_PID > vm.pid
        echo "Firecracker VM started with PID $VM_PID"
    else
        echo "🖥️  Starting TDX test VM with QEMU..."
        ./launch-qemu-vm.sh > vm.log 2>&1 &
        VM_PID=$!
        echo $VM_PID > vm.pid
        echo "QEMU VM started with PID $VM_PID"
    fi
    
    # Wait for SSH to be ready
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
                echo "Last 20 lines of VM log:"
                tail -20 vm.log
            else
                echo "VM process not running"
                echo "Full VM log:"
                cat vm.log
            fi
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

            # VM files will be built on remote, no need to copy
            return True

    except subprocess.CalledProcessError as e:
        click.echo(f"❌ Git operation failed: {e}")
        return False
    except Exception as e:
        click.echo(f"❌ Sync failed: {e}")
        return False


@test.command()
@click.option("--vm-engine", type=click.Choice(["qemu", "firecracker"]), default="qemu", help="VM engine to use")
def unit(vm_engine):
    """Run Rust unit tests in TDX test VM"""
    click.echo(f"🧪 Running unit tests in TDX test VM ({vm_engine})...")

    # Ensure test VM is running and synced
    if not sync_and_ensure_test_vm(vm_engine):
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


if __name__ == "__main__":
    cli()
