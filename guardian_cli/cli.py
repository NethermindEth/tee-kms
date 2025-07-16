"""Main CLI interface for Guardian"""

import click
import subprocess
import os
from .setup import GuardianSetup
from .config import GuardianConfig, get_config
from .connection_manager import get_connection_manager, TeeLogger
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

    from .textual_display import launch_tui

    from .vm import is_vm_running_and_ready, sync_code_to_host, ensure_test_vm

    if command:
        # Setup logging FIRST - before any potential failures
        log_file_path = os.path.join(os.getcwd(), "logs", "guardian_ssh.log")
        logger = TeeLogger(log_file_path)

        try:
            cmd_str = " ".join(command)
            logger.write(f"Starting guardian ssh command: {cmd_str}")

            ssh_cmd = f"""
            cd {workspace}/test-vm-instance &&
            ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no guardian@172.16.0.2 "{cmd_str}"
            """

            # Check if VM is already running and ready
            if is_vm_running_and_ready():
                logger.write("✓ VM already running and ready - connecting directly")

                display = launch_tui(logger, f"guardian ssh {cmd_str}")
                with display.live_display() as update:
                    display.set_current_step("execute", f"Executing command: {cmd_str}")
                    try:
                        for line in conn_manager.execute_command_streaming(ssh_cmd, logger):
                            display.add_output(line)
                            update()
                        display.clear_current_step()
                        display.add_output("✓ Command completed successfully", important=True)
                        display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                        update()
                    except Exception as e:
                        display.add_output(f"❌ Command failed: {e}", important=True)
                        display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                        display.clear_current_step()
                        update()
            else:
                # VM not ready - do full setup
                logger.write("VM not ready - performing full setup...")

                display = launch_tui(logger, f"guardian ssh {cmd_str}")
                with display.live_display() as update:
                    # Sync code to host
                    display.set_current_step("sync", "Syncing code to remote host")
                    if not sync_code_to_host(display):
                        display.add_output("❌ Failed to sync code", important=True)
                        display.clear_current_step()
                        return
                    display.add_output("✓ Code synced successfully", important=True)

                    # Ensure VM is running
                    if not ensure_test_vm(display):
                        display.add_output("❌ Failed to setup test VM", important=True)
                        return

                    # Execute command
                    display.set_current_step("execute", f"Executing command: {cmd_str}")
                    try:
                        for line in conn_manager.execute_command_streaming(ssh_cmd, logger):
                            display.add_output(line)
                            update()
                        display.clear_current_step()
                        display.add_output("✓ Command completed successfully", important=True)
                        display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                        update()
                    except Exception as e:
                        display.add_output(f"❌ Command failed: {e}", important=True)
                        display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                        display.clear_current_step()
                        update()
        finally:
            logger.close()
    else:
        # Interactive SSH session
        click.echo("🔗 Starting interactive SSH session...")

        # Check if VM is already running and ready
        if is_vm_running_and_ready():
            click.echo("✓ VM already running and ready - connecting directly")
        else:
            # VM not ready - do full setup
            click.echo("VM not ready - performing setup...")
            if not sync_and_ensure_test_vm():
                click.echo("❌ Failed to setup test VM")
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
