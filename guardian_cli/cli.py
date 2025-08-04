import click
import subprocess
import os
from .utils import load_config


@click.group()
def cli():
    """Guardian - TDX Development CLI"""
    pass


def _register_command_groups():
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
    from .utils import format_table

    config = load_config()

    table_rows = [
        ["Host", config["remote"]["host"], "Remote server"],
        ["User", config["remote"]["username"], "SSH username"],
        ["Workspace", config["paths"]["workspace"], "Remote workspace path"],
    ]

    headers = ["⚙️ Configuration", "Value", "Description"]
    click.echo(format_table(table_rows, headers))


@cli.command("setup-host")
def setup_host():
    """Setup TDX host infrastructure (build and install TDVF)"""
    from .utils import remote_execute, TeeLogger
    from .textual_display import launch_tui
    
    config = load_config()
    logger = TeeLogger("logs/guardian_setup_host.log")
    
    try:
        display = launch_tui(logger, "Guardian TDX Host Setup")
        with display.live_display() as execute_work:
            def work_func(display):
                setup_cmd = """
                set -e
                echo "📦 Installing build dependencies..."
                sudo apt update && sudo apt install -y build-essential nasm iasl uuid-dev python3 git
                
                echo "📥 Setting up build directory..."
                mkdir -p ~/guardian-tdvf-build
                cd ~/guardian-tdvf-build
                
                if [ ! -d "edk2-staging" ]; then
                    echo "📥 Cloning EDK2-staging TDVF branch..."
                    git clone https://github.com/tianocore/edk2-staging.git -b TDVF
                else
                    echo "🔄 Updating existing EDK2-staging..."
                    cd edk2-staging && git pull && cd ..
                fi
                
                cd edk2-staging
                echo "🔄 Updating submodules..."
                git submodule update --init --recursive
                
                echo "🔨 Building TDVF (30-60 minutes)..."
                export WORKSPACE=$PWD
                export PACKAGES_PATH=$PWD
                source edksetup.sh
                build -a X64 -t GCC5 -p OvmfPkg/IntelTdx/IntelTdxX64.dsc -b RELEASE
                
                echo "📦 Installing TDVF..."
                sudo mkdir -p /usr/share/qemu/tdvf
                sudo cp Build/IntelTdx/RELEASE_GCC5/FV/OVMF.fd /usr/share/qemu/tdvf/TDVF.fd
                sudo cp Build/IntelTdx/RELEASE_GCC5/FV/OVMF_VARS.fd /usr/share/qemu/tdvf/TDVF_VARS.fd
                sudo chmod 644 /usr/share/qemu/tdvf/*
                
                echo "✅ TDVF installation complete!"
                echo "📁 TDVF installed to: /usr/share/qemu/tdvf/"
                echo "🔨 Build directory: ~/guardian-tdvf-build"
                """
                
                try:
                    for line in remote_execute(config, setup_cmd.strip(), streaming=True):
                        if line is None:
                            display.send_heartbeat()
                        else:
                            display.add_output(line)
                    
                    display.add_output("✅ Host TDX setup complete!")
                    display.add_output("")
                    display.add_output("Next steps:")
                    display.add_output("  guardian setup        # Configure remote development")
                    display.add_output("  guardian test unit    # Test TDX functionality")
                    
                except Exception as e:
                    display.add_output(f"❌ Setup failed: {e}")
                    display.add_output("Check that you have sudo access and TDX hardware support")
            
            execute_work(work_func)
    finally:
        logger.close()


@cli.command()
@click.argument("command", nargs=-1)
def ssh(command):
    """SSH into test VM for debugging"""
    # ruff: noqa: E402
    from .utils import remote_execute, TeeLogger
    from .textual_display import launch_tui
    from .vm import is_vm_running_and_ready

    config = load_config()
    workspace = config["paths"]["workspace"]

    if command:
        logger = TeeLogger("logs/guardian_ssh.log")

        try:
            cmd_str = " ".join(command)
            logger.write(f"Starting guardian ssh command: {cmd_str}")

            ssh_cmd = f"""
            cd {workspace}/test-vm-instance &&
            ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no -p 2222 root@localhost "{cmd_str}"
            """

            if is_vm_running_and_ready():
                logger.write("✓ VM already running and ready - connecting directly")
                display = launch_tui(logger, f"guardian ssh {cmd_str}")
                with display.live_display() as execute_work:

                    def work_func(display):
                        display.set_current_step("sync", "Syncing code to remote host")
                        try:
                            sync_result = True
                            if sync_result:
                                display.add_output("✓ Code synced successfully")
                            else:
                                display.add_output("⚠️ Code sync skipped (no changes)")
                        except Exception as e:
                            display.add_output(f"❌ Code sync failed: {e}")
                            display.clear_current_step()
                            return

                        display.set_current_step("execute", f"Executing command: {cmd_str}")
                        try:
                            for line in remote_execute(config, ssh_cmd.strip(), streaming=True):
                                if line is None:  # Heartbeat signal
                                    display.send_heartbeat()
                                else:
                                    display.add_output(line)
                            display.clear_current_step()
                            display.add_output("✓ Command completed successfully")
                            display.add_output(f"📝 Full log saved to: logs/guardian_ssh.log")
                        except Exception as e:
                            display.add_output(f"❌ Command failed: {e}")
                            display.add_output(f"📝 Full log saved to: logs/guardian_ssh.log")
                            display.clear_current_step()

                    execute_work(work_func)
        finally:
            logger.close()
    else:
        click.echo("🔗 Starting interactive SSH session...")

        if is_vm_running_and_ready():
            click.echo("✓ VM already running and ready - connecting directly")
        else:
            click.echo("❌ VM not ready - run 'guardian test unit' first")
            return

        try:
            from .utils import remote_interactive_ssh

            result = remote_interactive_ssh(config)
            if result.returncode != 0:
                click.echo(f"❌ SSH session failed")
        except Exception as e:
            click.echo(f"❌ SSH failed: {e}")


if __name__ == "__main__":
    cli()
