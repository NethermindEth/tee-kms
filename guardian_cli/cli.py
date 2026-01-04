import os

import click

from .test import test
from .vm_control import vm
from .tunnel import tunnel


@click.group()
@click.option(
    "--parallel",
    type=click.IntRange(0, 9),
    help="Parallel workspace slot (0-9) for multi-worktree testing",
)
def cli(parallel):
    """Guardian - TDX Development CLI"""
    if parallel is not None:
        os.environ["GUARDIAN_PARALLEL"] = str(parallel)


cli.add_command(test)
cli.add_command(vm)
cli.add_command(tunnel)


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
@click.argument("command", nargs=-1, required=False)
@click.option("--target", "-t", type=int, default=10, help="Bridge network address suffix (expands to 192.168.122.N)")
@click.option(
    "--initial-command", "-i", default=None, help="Command to run initially (Ctrl+C to exit and continue in shell)"
)
@click.option("--workdir", "-w", default=None, help="Working directory for initial command")
def ssh(command, target, initial_command, workdir):
    """SSH into VM on bridge network (192.168.122.0/24)

    Uses ProxyJump through remote host. Common targets: 10 (guest), 20-24 (test VMs).

    \b
    Examples:
      guardian ssh                    # SSH to guest VM (192.168.122.10)
      guardian ssh --target 20        # SSH to test VM 1
      guardian ssh "cargo test"       # Run command in guest VM
      guardian ssh -t 20 -i "tail -f /var/log/messages"
    """
    from .utils import load_config, remote_execute, build_shell_wrapper, SSHResult
    import subprocess

    config = load_config()
    target_ip = f"192.168.122.{target}"

    if command:
        # Execute command with captured output (non-streaming)
        result = remote_execute(config, " ".join(command), streaming=False, target=target_ip)
        click.echo(result.stdout, nl=False)
        if result.stderr:
            click.echo(result.stderr, nl=False, err=True)
        if result.returncode != 0:
            raise SystemExit(result.returncode)
    else:
        # Interactive shell with optional initial command
        # Use bash for dev VM (target 10), sh for test VMs (busybox only has sh)
        shell = "bash" if target == 10 else "sh"
        cmd = build_shell_wrapper(initial_command, workdir, shell=shell) if initial_command else shell
        # Interactive sessions should not have timeout (use None)
        exit_code = remote_execute(
            config, cmd, streaming=True, target=target_ip, allocate_tty=True, raise_on_nonzero=False, timeout=None
        )
        if exit_code != 0:
            raise SystemExit(exit_code)


@cli.command()
@click.argument("command", nargs=-1, required=False)
@click.option(
    "--initial-command", "-i", default=None, help="Command to run initially (Ctrl+C to exit and continue in shell)"
)
@click.option("--workdir", "-w", default=None, help="Working directory for initial command")
def ssh_host(command, initial_command, workdir):
    """SSH directly to remote host

    Connects directly to the remote host (no ProxyJump).

    \b
    Examples:
      guardian ssh-host                        # Interactive shell
      guardian ssh-host "docker compose ps"    # Run command and exit
      guardian ssh-host -i "docker compose up" -w /path  # Run command then shell
    """
    from .utils import load_config, remote_execute, build_shell_wrapper

    config = load_config()

    if command:
        result = remote_execute(config, " ".join(command), streaming=False, target=None)
        click.echo(result.stdout, nl=False)
        if result.stderr:
            click.echo(result.stderr, nl=False, err=True)
        if result.returncode != 0:
            raise SystemExit(result.returncode)
    else:
        cmd = build_shell_wrapper(initial_command, workdir) if initial_command else "bash"
        exit_code = remote_execute(
            config, cmd, streaming=True, target=None, allocate_tty=True, raise_on_nonzero=False, timeout=None
        )
        if exit_code != 0:
            raise SystemExit(exit_code)


if __name__ == "__main__":
    cli()
