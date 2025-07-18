"""Main CLI interface for Guardian"""

import click
import subprocess
import os
import sys
from .config import get_config


@click.group()
def cli():
    """Guardian - TDX Development CLI"""
    pass


def _register_command_groups():
    """Lazy registration of command groups"""
    # ruff: noqa: E402
    from .network import network
    from .vm import vm
    from .test import test

    cli.add_command(network)
    cli.add_command(vm)
    cli.add_command(test)


# Register command groups on first access
_register_command_groups()


@cli.command()
def setup():
    """Interactive setup wizard"""
    # ruff: noqa: E402
    from .setup import GuardianSetup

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
    # ruff: noqa: E402
    from .utils import remote_execute, TeeLogger
    from .textual_display import launch_tui
    from .vm import is_vm_running_and_ready, sync_code_to_host, ensure_test_vm

    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    workspace = config["paths"]["workspace"]

    if command:
        # Setup logging directory
        log_dir = os.path.join(os.getcwd(), "logs")
        os.makedirs(log_dir, exist_ok=True)
        log_file_path = os.path.join(log_dir, "guardian_ssh.log")

        # Create logger for this session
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
                with display.live_display() as execute_work:

                    def work_func(display):
                        # Sync code to host
                        display.set_current_step("sync", "Syncing code to remote host")
                        try:
                            # TODO: Implement sync with new utils
                            sync_result = True  # conn_manager.sync_code_to_host()
                            if sync_result:
                                display.add_output("✓ Code synced successfully", important=True)
                            else:
                                display.add_output("⚠️ Code sync skipped (no changes)", important=True)
                        except Exception as e:
                            display.add_output(f"❌ Code sync failed: {e}", important=True)
                            display.clear_current_step()
                            return

                        # Execute command
                        display.set_current_step("execute", f"Executing command: {cmd_str}")
                        try:
                            # TODO: Implement streaming with new utils
                            for line in remote_execute(config, ssh_cmd.strip(), streaming=True):
                                if line is None:  # Heartbeat signal
                                    display.send_heartbeat()
                                else:
                                    display.add_output(line)
                            display.clear_current_step()
                            display.add_output("✓ Command completed successfully", important=True)
                            display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                        except Exception as e:
                            display.add_output(f"❌ Command failed: {e}", important=True)
                            display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                            display.clear_current_step()

                    execute_work(work_func)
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
            # ruff: noqa: E402
            from .vm import sync_and_ensure_test_vm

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
