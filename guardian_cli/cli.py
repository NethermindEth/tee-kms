import click
from .vm import vm
from .test import test


@click.group()
def cli():
    """Guardian - TDX Development CLI"""
    pass


cli.add_command(vm)
cli.add_command(test)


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
    from .utils import format_table, load_config

    config = load_config()

    table_rows = [
        ["Host", config["remote"]["host"], "Remote server"],
        ["User", config["remote"]["username"], "SSH username"],
        ["Workspace", config["paths"]["workspace"], "Remote workspace path"],
    ]

    headers = ["⚙️ Configuration", "Value", "Description"]
    click.echo(format_table(table_rows, headers))


@cli.command()
@click.argument("command", nargs=-1)
def ssh(command):
    """SSH directly into guest VM via ProxyJump"""
    from .utils import load_config
    import subprocess

    config = load_config()
    remote = config["remote"]

    if command:
        cmd_str = " ".join(command)
        ssh_cmd = f'ssh -i {remote["ssh_key"]} -o StrictHostKeyChecking=no -o ProxyJump={remote["username"]}@{remote["host"]} -p 2222 root@localhost "{cmd_str}"'
        result = subprocess.run(ssh_cmd, shell=True)
        if result.returncode != 0:
            click.echo(f"❌ Command failed")
    else:
        click.echo("🔗 Connecting to guest VM...")
        ssh_cmd = f"ssh -i {remote['ssh_key']} -o StrictHostKeyChecking=no -o ProxyJump={remote['username']}@{remote['host']} -p 2222 -t root@localhost"
        subprocess.run(ssh_cmd, shell=True)


@cli.command()
def diagnose():
    """Diagnose SSH connectivity to guest VM"""
    from .utils import load_config, remote_execute
    import subprocess
    
    config = load_config()
    remote = config["remote"]
    
    click.echo("🔍 Testing connectivity chain...")
    
    click.echo("\n1️⃣ Testing remote host SSH...")
    result = remote_execute(config, "echo 'connected'")
    if result.returncode == 0 and "connected" in result.stdout:
        click.echo("   ✅ Remote host reachable")
    else:
        click.echo("   ❌ Remote host unreachable")
        return
    
    click.echo("\n2️⃣ Checking QEMU process...")
    result = remote_execute(config, "pgrep -f 'guardian-tdx-vm' && echo 'running' || echo 'not running'")
    if "running" in result.stdout:
        click.echo("   ✅ Guest VM process running")
    else:
        click.echo("   ❌ Guest VM not running")
        return
    
    click.echo("\n3️⃣ Testing guest VM SSH (port 2222)...")
    result = remote_execute(config, 'ssh -o ConnectTimeout=5 -o StrictHostKeyChecking=no -p 2222 root@localhost "echo connected" 2>/dev/null')
    if "connected" in result.stdout:
        click.echo("   ✅ Guest VM SSH responding")
    else:
        click.echo("   ❌ Guest VM SSH not responding")
        return
    
    click.echo("\n4️⃣ Testing ProxyJump from local...")
    ssh_cmd = f'ssh -i {remote["ssh_key"]} -o ConnectTimeout=5 -o StrictHostKeyChecking=no -o ProxyJump={remote["username"]}@{remote["host"]} -p 2222 root@localhost "echo connected"'
    result = subprocess.run(ssh_cmd, shell=True, capture_output=True, text=True)
    if result.returncode == 0 and "connected" in result.stdout:
        click.echo("   ✅ ProxyJump working")
    else:
        click.echo("   ❌ ProxyJump failed")
        return
    
    click.echo("\n5️⃣ Checking /workspace directory...")
    ssh_cmd = f'ssh -i {remote["ssh_key"]} -o ConnectTimeout=5 -o StrictHostKeyChecking=no -o ProxyJump={remote["username"]}@{remote["host"]} -p 2222 root@localhost "ls -la /workspace"'
    result = subprocess.run(ssh_cmd, shell=True, capture_output=True, text=True)
    if result.returncode == 0:
        click.echo("   ✅ /workspace exists")
    else:
        click.echo("   ❌ /workspace missing")
        return
    
    click.echo("\n6️⃣ Checking Rust toolchain...")
    ssh_cmd = f'ssh -i {remote["ssh_key"]} -o ConnectTimeout=5 -o StrictHostKeyChecking=no -o ProxyJump={remote["username"]}@{remote["host"]} -p 2222 root@localhost "cargo --version && rustc --version"'
    result = subprocess.run(ssh_cmd, shell=True, capture_output=True, text=True)
    if result.returncode == 0 and "cargo" in result.stdout:
        click.echo("   ✅ Rust toolchain available")
    else:
        click.echo("   ❌ Rust toolchain missing")
        return
    
    click.echo("\n✅ All connectivity and environment tests passed!")


if __name__ == "__main__":
    cli()
