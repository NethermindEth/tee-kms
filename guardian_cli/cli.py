"""Main CLI interface for Guardian"""

import click
import subprocess
from .setup import GuardianSetup
from .config import GuardianConfig, get_config
from .connection_manager import get_connection_manager
from .network import network
from .vm import vm, sync_and_ensure_test_vm
from .test import test


@click.group()
def cli():
    """Guardian - TDX Development CLI"""
    pass


# Register command groups from modules
cli.add_command(network)
cli.add_command(vm)
cli.add_command(test)


@cli.command()
def setup():
    """Interactive setup wizard"""
    setup_wizard = GuardianSetup()
    setup_wizard.run_setup()


@cli.command()
def config():
    """Show current configuration"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    click.echo(f"Host: {config['remote']['host']}")
    click.echo(f"User: {config['remote']['username']}")
    click.echo(f"Workspace: {config['paths']['workspace']}")


@cli.command()
@click.argument("command", nargs=-1)
def ssh(command):
    """SSH into test VM for debugging"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    try:
        from .rich_display import create_rich_display

        rich_available = True
    except ImportError:
        rich_available = False

    if command and rich_available:
        # Execute single command with rich display
        cmd_str = " ".join(command)
        ssh_cmd = f"""
        cd {workspace}/test-vm-instance &&
        ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no guardian@172.16.0.2 "{cmd_str}"
        """

        # Ensure test VM is running and synced
        if not sync_and_ensure_test_vm():
            return

        display = create_rich_display()
        with display.live_display() as update:
            display.start_step(f"Executing command: {cmd_str}")
            try:
                for line in conn_manager.execute_command_streaming(ssh_cmd):
                    display.add_output(line)
                    update()
                display.complete_step(success=True)
            except Exception as e:
                display.add_output(f"❌ Command failed: {e}", important=True)
                display.complete_step(success=False)
    elif command:
        # Execute single command without rich display
        # Ensure test VM is running and synced
        if not sync_and_ensure_test_vm():
            return

        cmd_str = " ".join(command)
        ssh_cmd = f"""
        cd {workspace}/test-vm-instance &&
        ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no guardian@172.16.0.2 "{cmd_str}"
        """

        try:
            for line in conn_manager.execute_command_streaming(ssh_cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Command failed: {e}")
    else:
        # Interactive SSH session (rich display not applicable)
        # Ensure test VM is running and synced
        if not sync_and_ensure_test_vm():
            return

        ssh_cmd = f"ssh -o StrictHostKeyChecking=no guardian@172.16.0.2"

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


if __name__ == "__main__":
    cli()
