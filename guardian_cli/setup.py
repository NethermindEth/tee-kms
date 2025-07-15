"""Interactive setup wizard for Guardian CLI"""

import click
import paramiko
from pathlib import Path
import subprocess
from .config import GuardianConfig, get_config


class GuardianSetup:
    def __init__(self):
        self.config_manager = get_config()

    def run_setup(self):
        """Interactive setup wizard"""
        click.echo("🛡️  Guardian TDX Development Setup")
        click.echo("=" * 40)

        # Get SSH key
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

        # Get server details
        click.echo("\n🖥️  Server Configuration")
        host = click.prompt("Server IP/hostname")
        username = click.prompt("Username", default="ubuntu")
        workspace = click.prompt("Workspace path", default="/home/ubuntu/guardian-workspace")

        # Test connection and setup everything
        click.echo("\n🔧 Connecting and setting up...")
        try:
            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            client.connect(hostname=host, username=username, key_filename=ssh_key, timeout=10)

            # Setup workspace and install deps
            setup_cmd = f"""
            mkdir -p {workspace}/{{tests,logs,vms,images,vm-configs}} &&
            python3 -m pip install --user pytest pytest-asyncio aiohttp requests
            """

            click.echo("📦 Setting up workspace...")
            stdin, stdout, stderr = client.exec_command(setup_cmd)
            exit_status = stdout.channel.recv_exit_status()

            if exit_status != 0:
                raise Exception("Setup failed")

            click.echo("✅ Setup complete")
            client.close()

            # Save config
            config = {
                "remote": {"host": host, "username": username, "port": 22, "ssh_key": ssh_key},
                "paths": {
                    "workspace": workspace,
                    "vm_configs": f"{workspace}/vm-configs",
                    "logs": f"{workspace}/logs",
                    "firecracker": f"{workspace}/firecracker",
                },
                "connection": {"pool_size": 3, "keepalive_interval": 30, "timeout": 300},
            }

            self.config_manager.save(config)

            click.echo("✅ Guardian setup complete!")
            click.echo(f"🔗 Remote host: {config['remote']['host']}")
            click.echo(f"👤 Username: {config['remote']['username']}")
            click.echo(f"📁 Workspace: {config['paths']['workspace']}")

            # Setup host networking
            click.echo("\n🌐 Setting up host networking for TDX VMs...")
            click.echo("This requires sudo access for network configuration.")

            if click.confirm("Setup host networking now?", default=True):
                from .cli import setup_host_networking

                if setup_host_networking():
                    click.echo("✅ Host networking configured successfully!")
                else:
                    click.echo("⚠️  Host networking setup failed. You can run it later with 'guardian network setup'")
            else:
                click.echo("⚠️  Skipping network setup. Run 'guardian network setup' later.")

            click.echo("")
            click.echo("Next steps:")
            click.echo("  guardian test unit    # Run Rust tests in TDX VM")
            click.echo("  guardian ssh          # SSH into test VM")
            click.echo("  guardian config       # Show current config")

        except Exception as e:
            click.echo(f"❌ Setup failed: {e}")
            raise click.Abort()
