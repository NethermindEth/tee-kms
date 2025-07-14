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
@click.option("--force", is_flag=True, help="Force reconfiguration")
def setup(force):
    """Setup Guardian configuration"""
    config_manager = GuardianConfig()
    if config_manager.exists() and not force:
        click.echo("Already configured. Use --force to reconfigure.")
        return
    GuardianSetup().run_setup()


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


# VM Commands
@cli.group()
def vm():
    """VM management"""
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

            # Stage all changes temporarily to include uncommitted changes
            subprocess.run(["git", "add", "."], check=True)

            # Create bundle with current state (including staged changes)
            result = subprocess.run(["git", "bundle", "create", bundle_path, "HEAD"], capture_output=True, text=True)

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
                git init
                git config user.email "guardian@localhost"
                git config user.name "Guardian CLI"
            fi
            """

            stdout, stderr = conn_manager.execute_command(init_cmd)
            if stderr and "already exists" not in stderr:
                click.echo(f"❌ Failed to initialize workspace: {stderr}")
                return False

            # Extract bundle and update workspace
            update_cmd = f"""
            cd {workspace} &&
            git bundle unbundle /tmp/current.bundle &&
            git reset --hard FETCH_HEAD &&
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


@vm.command()
@click.option("--vm-id", required=True)
@click.option("--memory", default=512)
@click.option("--vcpus", default=1)
def start(vm_id, memory, vcpus):
    """Start VM"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    cmd = f"""
    mkdir -p {workspace}/vms/{vm_id} &&
    cd {workspace}/vms/{vm_id} &&
    firecracker --api-sock firecracker.socket &
    echo $! > firecracker.pid
    """

    stdout, stderr = conn_manager.execute_command(cmd)
    if stderr:
        click.echo(f"❌ {stderr}")
    else:
        click.echo(f"✅ VM {vm_id} started")


@vm.command()
@click.option("--vm-id", required=True)
def stop(vm_id):
    """Stop VM"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    cmd = f"cd {workspace}/vms/{vm_id} && kill $(cat firecracker.pid) && rm firecracker.pid"
    stdout, stderr = conn_manager.execute_command(cmd)

    if stderr:
        click.echo(f"❌ {stderr}")
    else:
        click.echo(f"✅ VM {vm_id} stopped")


@vm.command(name="list")
def list_vms():
    """List VMs"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    stdout, stderr = conn_manager.execute_command(f"ls {workspace}/vms/ 2>/dev/null || echo 'No VMs'")
    click.echo(stdout)


# Test Commands
@cli.group()
def test():
    """Test execution"""
    pass


@test.command()
@click.option("--tdx", is_flag=True, help="Run tests inside TDX VM with hardware access")
def unit(tdx):
    """Run Rust unit tests on TDX hardware"""
    if not sync_current_state():
        return

    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    if tdx:
        # Run tests in TDX VM using test image with overlay filesystem
        cmd = f"""
        cd {workspace} &&
        echo "Building TDX test image..." &&
        nix-build nix/test-image.nix -o test-image &&
        echo "Starting TDX VM for unit tests..." &&
        # Create temporary directory for VM
        VM_DIR=/tmp/tdx-test-$$ &&
        mkdir -p $VM_DIR &&
        cd $VM_DIR &&
        # Copy workspace to VM directory for overlay mounting
        cp -r {workspace}/* . &&
        # Start Firecracker VM with test image
        firecracker --api-sock ./fc.sock --config-file <(cat <<EOF
{{
  "boot-source": {{
    "kernel_image_path": "{workspace}/test-image/test-kernel",
    "initrd_path": "{workspace}/test-image/test-initramfs.gz",
    "boot_args": "console=ttyS0 init=/init"
  }},
  "drives": [{{
    "drive_id": "workspace",
    "path_on_host": "$PWD",
    "is_root_device": false,
    "is_read_only": false
  }}],
  "machine-config": {{
    "vcpu_count": 2,
    "mem_size_mib": 1024
  }},
  "logger": {{
    "log_path": "./firecracker.log",
    "level": "Info"
  }}
}}
EOF
) &&
        echo "TDX VM test completed" &&
        # Cleanup
        rm -rf $VM_DIR
        """
    else:
        # Run tests normally on remote host
        cmd = f"cd {workspace} && cargo test"

    try:
        for line in conn_manager.execute_command_streaming(cmd):
            click.echo(line)
    except Exception as e:
        click.echo(f"❌ Unit tests failed: {e}")


@test.command()
@click.option("--file", help="Specific test file to run")
def integration(file):
    """Run Python integration tests on TDX hardware"""
    if not sync_current_state():
        return

    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    if file:
        cmd = f"cd {workspace} && python3 -m pytest tests/{file} -v"
    else:
        cmd = f"cd {workspace} && python3 -m pytest tests/ -v"

    try:
        for line in conn_manager.execute_command_streaming(cmd):
            click.echo(line)
    except Exception as e:
        click.echo(f"❌ Integration tests failed: {e}")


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
