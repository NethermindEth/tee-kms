import click
from .test import test


@click.group()
def cli():
    """Guardian - TDX Development CLI"""
    pass


cli.add_command(test)


@cli.command()
def setup():
    """Interactive setup wizard"""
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

    headers = ["Configuration", "Value", "Description"]
    click.echo(format_table(table_rows, headers))


@cli.command()
@click.argument("command", nargs=-1)
def ssh(command):
    """SSH into dev VM via ProxyJump"""
    from .utils import load_config, remote_execute, _build_ssh_cmd, GUEST_VM_IP, SSHResult
    import subprocess

    config = load_config()

    if command:
        # Execute command with captured output (non-streaming)
        result = remote_execute(config, " ".join(command), streaming=False, target=GUEST_VM_IP)
        # Type narrowing: streaming=False returns SSHResult
        assert isinstance(result, SSHResult)
        click.echo(result.stdout, nl=False)
        if result.stderr:
            click.echo(result.stderr, nl=False, err=True)
        if result.returncode != 0:
            raise SystemExit(result.returncode)
    else:
        # Interactive shell - use optimized SSH command with connection multiplexing
        ssh_cmd = _build_ssh_cmd(config, target=GUEST_VM_IP, tty=True)
        result = subprocess.run(ssh_cmd)
        if result.returncode != 0:
            raise SystemExit(result.returncode)


if __name__ == "__main__":
    cli()
