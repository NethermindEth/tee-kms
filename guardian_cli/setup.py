import click
from pathlib import Path
import subprocess
from .utils import load_config, save_config


class GuardianSetup:
    def __init__(self):
        pass

    def run_setup(self):
        click.echo("🛡️  Guardian TDX Development Setup")
        click.echo("=" * 40)

        click.echo("\n🔑 SSH Key Selection")
        ssh_dir = Path.home() / ".ssh"
        key_files = [str(f) for f in ssh_dir.glob("*") if f.is_file() and not f.name.endswith(".pub")]

        if not key_files:
            click.echo("❌ No SSH keys found. Generating new key...")
            key_path = ssh_dir / "guardian_key"
            subprocess.run(["ssh-keygen", "-t", "ed25519", "-f", str(key_path), "-N", ""], check=True)
            click.echo(f"✅ Generated: {key_path}")
            with open(f"{key_path}.pub") as f:
                click.echo(f"📋 Add this to your server: {f.read()}")
            click.pause("Press Enter after adding the key...")
            ssh_key = str(key_path)
        else:
            click.echo("Found keys:")
            for i, key in enumerate(key_files[:5]):  # Show max 5
                click.echo(f"  {i + 1}. {key}")
            choice = click.prompt("Select key", type=int, default=1)
            ssh_key = key_files[choice - 1]

        click.echo("\n🖥️  Server Configuration")
        host = click.prompt("Server IP/hostname")
        username = click.prompt("Username", default="ubuntu")
        workspace = click.prompt("Workspace path", default="/home/ubuntu/guardian-workspace")

        click.echo("\n🔧 Connecting and setting up...")
        try:
            # ruff: noqa: E402
            import paramiko

            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(hostname=host, username=username, key_filename=ssh_key, timeout=10)

            setup_cmd = f"""
            mkdir -p {workspace}/{{tests,logs}} &&
            python3 -m pip install --user pytest pytest-asyncio aiohttp requests
            """

            click.echo("📦 Setting up workspace...")
            stdin, stdout, stderr = client.exec_command(setup_cmd)
            exit_status = stdout.channel.recv_exit_status()

            if exit_status != 0:
                raise Exception("Setup failed")

            click.echo("✅ Setup complete")
            client.close()

            config = {
                "remote": {"host": host, "username": username, "port": 22, "ssh_key": ssh_key},
                "paths": {
                    "workspace": workspace,
                    "logs": f"{workspace}/logs",
                },
                "connection": {"pool_size": 3, "keepalive_interval": 30, "timeout": 300},
            }

            save_config(config)

            click.echo("✅ Guardian setup complete!")
            click.echo(f"🔗 Remote host: {config['remote']['host']}")
            click.echo(f"👤 Username: {config['remote']['username']}")
            click.echo(f"📁 Workspace: {config['paths']['workspace']}")

            click.echo("\n🌐 Network Configuration:")
            click.echo("Network setup will be handled automatically on the remote host when needed.")
            click.echo("No local network configuration required.")

            click.echo("")
            click.echo("Next steps:")
            click.echo("  guardian test unit    # Run Rust tests in TDX VM")
            click.echo("  guardian ssh          # SSH into test VM")
            click.echo("  guardian config       # Show current config")

        except Exception as e:
            click.echo(f"❌ Setup failed: {e}")
            raise click.Abort()


def setup_host():
    """Setup TDX host using Canonical's official method"""
    from .utils import remote_execute, TeeLogger, load_config
    from .textual_display import launch_tui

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
