"""Main CLI interface for Guardian"""

import click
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


@vm.command()
def list():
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
@click.option("--file", help="Test file to run")
def run(file):
    """Run tests"""
    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    if file:
        cmd = f"cd {workspace} && python3 -m pytest tests/{file}"
    else:
        cmd = f"cd {workspace} && python3 -m pytest tests/"

    try:
        for line in conn_manager.execute_command_streaming(cmd):
            click.echo(line)
    except Exception as e:
        click.echo(f"❌ Tests failed: {e}")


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


# Sync Commands
@cli.group()
def sync():
    """File sync"""
    pass


@sync.command()
@click.option("--source", required=True)
def push(source):
    """Push files to remote"""
    config_manager = GuardianConfig()
    remote = config_manager.get_remote_config()
    workspace = config_manager.get_paths_config()["workspace"]

    import subprocess

    cmd = [
        "rsync",
        "-avz",
        "--delete",
        f"{source}/",
        f"{remote['username']}@{remote['host']}:{workspace}/",
        "-e",
        f"ssh -i {remote['ssh_key']}",
    ]

    result = subprocess.run(cmd)
    if result.returncode == 0:
        click.echo("✅ Sync complete")
    else:
        click.echo("❌ Sync failed")


@sync.command()
@click.option("--target", required=True)
def pull(target):
    """Pull files from remote"""
    config_manager = GuardianConfig()
    remote = config_manager.get_remote_config()
    workspace = config_manager.get_paths_config()["workspace"]

    import subprocess

    cmd = [
        "rsync",
        "-avz",
        "--delete",
        f"{remote['username']}@{remote['host']}:{workspace}/",
        f"{target}/",
        "-e",
        f"ssh -i {remote['ssh_key']}",
    ]

    result = subprocess.run(cmd)
    if result.returncode == 0:
        click.echo("✅ Sync complete")
    else:
        click.echo("❌ Sync failed")


if __name__ == "__main__":
    cli()
