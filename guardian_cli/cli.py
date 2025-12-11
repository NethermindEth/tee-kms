import click
from .vm import vm
from .test import test
from .cluster import cluster


@click.group()
def cli():
    """Guardian - TDX Development CLI"""
    pass


cli.add_command(vm)
cli.add_command(test)
cli.add_command(cluster)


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
    from .utils import load_config
    import subprocess

    config = load_config()
    remote = config["remote"]

    ssh_cmd = [
        "ssh",
        "-i",
        remote["ssh_key"],
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        f"ProxyJump={remote['username']}@{remote['host']}",
    ]

    if command:
        ssh_cmd.extend([f"root@192.168.122.10", " ".join(command)])
    else:
        ssh_cmd.extend(["-t", f"root@192.168.122.10"])

    result = subprocess.run(ssh_cmd)
    if command and result.returncode != 0:
        raise SystemExit(result.returncode)


if __name__ == "__main__":
    cli()
