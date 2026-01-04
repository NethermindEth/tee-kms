import click
import subprocess
from pathlib import Path


def _needs_sudo():
    """Check if we need sudo (not running as root)."""
    import os

    return os.geteuid() != 0


def _run_with_sudo(cmd: list[str]) -> subprocess.CompletedProcess:
    """Execute command with sudo if needed."""
    if _needs_sudo():
        cmd = ["sudo"] + cmd
    return subprocess.run(cmd, capture_output=True, text=True)


@click.group()
def tunnel():
    """Manage network tunnel to Guardian infrastructure"""
    pass


@tunnel.command()
@click.option("--routes", "-r", multiple=True, default=["192.168.122.0/24", "172.20.0.0/16"])
@click.option("--daemon/--foreground", default=False)
def start(routes, daemon):
    """Start sshuttle tunnel to TDX host"""
    from .utils import load_config, SSH_OPTIONS, require_tdx_host_ssh

    if subprocess.run(["pgrep", "-f", "sshuttle"], capture_output=True).returncode == 0:
        raise click.ClickException("Tunnel already running")

    config = load_config()
    if not config or "remote" not in config:
        raise click.ClickException("Not configured. Run: guardian setup")

    require_tdx_host_ssh(config)

    remote = config["remote"]
    ssh_cmd = f"ssh -i {remote['ssh_key']} {' '.join(SSH_OPTIONS)} -C"

    cmd = ["sshuttle", "-r", f"{remote['username']}@{remote['host']}", "--ssh-cmd", ssh_cmd, *routes]

    if daemon:
        pidfile = Path.home() / ".guardian" / "sshuttle.pid"
        pidfile.parent.mkdir(exist_ok=True)
        cmd.extend(["--daemon", "--pidfile", str(pidfile)])

    try:
        # Run sshuttle without sudo wrapper - it handles privilege escalation
        # internally for firewall rules while keeping SSH as the current user
        # (required for SSH agent access)
        result = subprocess.run(cmd)
        if result.returncode != 0:
            raise click.ClickException(f"Failed to start tunnel (exit code {result.returncode})")
        if daemon:
            click.echo("[OK] Tunnel started")
    except KeyboardInterrupt:
        click.echo("\nStopped")


@tunnel.command()
def stop():
    """Stop running tunnel"""
    result = _run_with_sudo(["pkill", "-f", "sshuttle.*192.168.122"])
    click.echo("[OK] Stopped" if result.returncode == 0 else "No tunnel running")


@tunnel.command()
def status():
    """Check tunnel status"""
    import socket

    if subprocess.run(["pgrep", "-f", "sshuttle"], capture_output=True).returncode != 0:
        raise click.ClickException("Tunnel not running")

    # Use TCP check instead of ping (sshuttle doesn't forward ICMP)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(2)
    try:
        sock.connect(("192.168.122.1", 22))
        sock.close()
        click.echo("[OK] Running and reachable")
    except (socket.timeout, ConnectionRefusedError, OSError):
        raise click.ClickException("Running but gateway unreachable (TCP check failed)")
    finally:
        sock.close()
