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


def verify_tdx_installation():
    """Verify TDX installation with minimal checks"""
    return """
    test -f /usr/share/qemu/OVMF_CODE.fd || test -f /usr/share/OVMF/OVMF_CODE.fd &&
    qemu-system-x86_64 --help | grep -q tdx &&
    echo "✅ TDX installation verified"
    """


def setup_host():
    from .utils import remote_execute, TeeLogger, load_config
    from .textual_display import launch_tui

    config = load_config()
    logger = TeeLogger("logs/guardian_setup_host.log")

    try:
        display = launch_tui(logger, "Guardian TDX Host Setup")
        with display.live_display() as execute_work:

            def work_func(display):
                # Check Ubuntu 24.04 exactly
                os_check_cmd = """
                if [ "$(lsb_release -rs 2>/dev/null)" != "24.04" ]; then
                    echo "❌ TDX requires Ubuntu 24.04 LTS exactly"
                    echo "💡 Current version: $(lsb_release -ds 2>/dev/null || echo 'Unknown')"
                    exit 1
                fi
                echo "✅ Ubuntu 24.04 LTS detected"
                """

                # Install Intel TDX stack
                install_cmd = """
                echo "📦 Installing Intel TDX stack..."
                cd /tmp
                
                # Download Intel TDX tools
                wget -q https://github.com/intel/tdx-tools/releases/download/2024.01.05/linux-image-tdx_6.8.0_amd64.deb || {
                    echo "❌ Failed to download TDX kernel"
                    exit 1
                }
                
                wget -q https://github.com/intel/tdx-tools/releases/download/2024.01.05/qemu-tdx_8.1.0_amd64.deb || {
                    echo "❌ Failed to download TDX QEMU"
                    exit 1
                }
                
                wget -q https://github.com/intel/tdx-tools/releases/download/2024.01.05/TDVF.fd || {
                    echo "❌ Failed to download TDVF firmware"
                    exit 1
                }
                
                # Install packages
                sudo dpkg -i linux-image-tdx_6.8.0_amd64.deb || {
                    echo "❌ Failed to install TDX kernel"
                    exit 1
                }
                
                sudo dpkg -i qemu-tdx_8.1.0_amd64.deb || {
                    echo "❌ Failed to install TDX QEMU"
                    exit 1
                }
                
                # Install TDVF firmware
                sudo mkdir -p /usr/share/qemu
                sudo cp TDVF.fd /usr/share/qemu/ || {
                    echo "❌ Failed to install TDVF firmware"
                    exit 1
                }
                
                echo "✅ Intel TDX stack installed"
                """

                # Configure GRUB
                grub_cmd = """
                echo "⚙️ Configuring GRUB for TDX..."
                
                # Backup current GRUB config
                sudo cp /etc/default/grub /etc/default/grub.backup
                
                # Add TDX kernel parameters
                if ! grep -q "kvm_intel.tdx=on" /etc/default/grub; then
                    sudo sed -i 's/GRUB_CMDLINE_LINUX=""/GRUB_CMDLINE_LINUX="kvm_intel.tdx=on nohibernate"/' /etc/default/grub
                    sudo sed -i 's/GRUB_CMDLINE_LINUX="\\([^"]*\\)"/GRUB_CMDLINE_LINUX="\\1 kvm_intel.tdx=on nohibernate"/' /etc/default/grub
                fi
                
                # Update GRUB
                sudo update-grub || {
                    echo "❌ Failed to update GRUB"
                    exit 1
                }
                
                echo "✅ GRUB configured for TDX"
                """

                # Final verification
                verify_cmd = """
                echo "🔍 Verifying TDX installation..."
                
                # Check kernel installed
                if [ ! -f /boot/vmlinuz-6.8.0-tdx ]; then
                    echo "❌ TDX kernel not found"
                    exit 1
                fi
                
                # Check QEMU TDX
                if ! qemu-system-x86_64 --version | grep -q tdx; then
                    echo "❌ TDX QEMU not installed"
                    exit 1
                fi
                
                # Check TDVF
                if [ ! -f /usr/share/qemu/TDVF.fd ]; then
                    echo "❌ TDVF firmware not found"
                    exit 1
                fi
                
                echo "✅ TDX installation verified"
                echo ""
                echo "🔄 REBOOT REQUIRED to enable TDX kernel"
                echo "💡 Run 'sudo reboot' then test with 'guardian vm diagnose'"
                """

                try:
                    display.set_current_step("check", "Checking OS compatibility")
                    for line in remote_execute(config, os_check_cmd.strip(), streaming=True):
                        if line is None:
                            display.send_heartbeat()
                        else:
                            display.add_output(line)

                    display.set_current_step("install", "Installing Intel TDX stack")
                    for line in remote_execute(config, install_cmd.strip(), streaming=True):
                        if line is None:
                            display.send_heartbeat()
                        else:
                            display.add_output(line)

                    display.set_current_step("grub", "Configuring GRUB")
                    for line in remote_execute(config, grub_cmd.strip(), streaming=True):
                        if line is None:
                            display.send_heartbeat()
                        else:
                            display.add_output(line)

                    display.set_current_step("verify", "Verifying installation")
                    for line in remote_execute(config, verify_cmd.strip(), streaming=True):
                        if line is None:
                            display.send_heartbeat()
                        else:
                            display.add_output(line)

                    display.clear_current_step()
                    display.add_output("✅ TDX host setup complete!")

                except Exception as e:
                    display.add_output(f"❌ Setup failed: {e}")
                    display.clear_current_step()

            execute_work(work_func)
    finally:
        logger.close()
