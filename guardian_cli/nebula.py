"""Nebula overlay network management."""

import base64
import json
import os
import socket
import subprocess
from pathlib import Path

import click

NEBULA_DIR = Path.home() / ".guardian" / "nebula"
PIDFILE = NEBULA_DIR / "nebula.pid"
STATE_FILE = NEBULA_DIR / "state.json"

# Lighthouse IPs for each host type
LIGHTHOUSE_IPS = {
    "tdx": "10.42.1.1",
    "sev": "10.42.2.1",
}


def _is_running() -> int | None:
    """Check if nebula is running, return PID or None."""
    if not PIDFILE.exists():
        return None
    try:
        pid = int(PIDFILE.read_text().strip())
        os.kill(pid, 0)  # Check if process exists
        return pid
    except (ValueError, ProcessLookupError, PermissionError):
        PIDFILE.unlink(missing_ok=True)
        return None


def _load_state() -> dict | None:
    """Load nebula state (ip, identity, expires)."""
    if not STATE_FILE.exists():
        return None
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return None


def _save_state(state: dict) -> None:
    """Save nebula state."""
    NEBULA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state))


@click.group()
def nebula():
    """Manage Nebula overlay network."""
    pass


@nebula.command()
def join():
    """Join Nebula network.

    Allocates a certificate from the cert API host using your identity.
    """
    from .utils import load_config, get_identity, find_cert_api_host, SSH_OPTIONS

    if _is_running():
        raise click.ClickException("Already connected. Run: guardian nebula leave")

    config = load_config()
    identity = get_identity(config)

    try:
        cert_api_host_type, cert_api_host = find_cert_api_host(config)
    except ValueError as e:
        raise click.ClickException(str(e))

    click.echo(f"Allocating certificate for '{identity}'...")

    # SSH to cert API host and run allocation command
    result = subprocess.run(
        [
            "ssh",
            *SSH_OPTIONS,
            f"{cert_api_host['username']}@{cert_api_host['address']}",
            f"nebula-user-cert allocate '{identity}'",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise click.ClickException(f"Failed to allocate cert: {result.stderr}")

    try:
        cert = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise click.ClickException(f"Invalid cert response: {result.stdout[:200]}")

    if "error" in cert:
        raise click.ClickException(cert["error"])

    # Write certs
    NEBULA_DIR.mkdir(parents=True, exist_ok=True)
    (NEBULA_DIR / "ca.crt").write_bytes(base64.b64decode(cert["ca"]))
    (NEBULA_DIR / "host.crt").write_bytes(base64.b64decode(cert["cert"]))
    (NEBULA_DIR / "host.key").write_bytes(base64.b64decode(cert["key"]))
    (NEBULA_DIR / "host.key").chmod(0o600)

    # Get lighthouse info from response
    lighthouse_ip = cert.get("lighthouse_ip", LIGHTHOUSE_IPS.get(cert_api_host_type, "10.42.1.1"))
    lighthouse_addr = cert.get("lighthouse", f"{cert_api_host['address']}:4242")

    # Build static_host_map with all configured hosts as lighthouses
    static_host_map = {lighthouse_ip: [lighthouse_addr]}
    lighthouse_hosts = [lighthouse_ip]

    # Add other configured hosts as lighthouses too
    for host_type, host_config in config.get("hosts", {}).items():
        nebula_ip = host_config.get("nebula_address", LIGHTHOUSE_IPS.get(host_type))
        if nebula_ip and nebula_ip != lighthouse_ip:
            static_host_map[nebula_ip] = [f"{host_config['address']}:4242"]
            lighthouse_hosts.append(nebula_ip)

    # Write nebula config
    nebula_config = {
        "pki": {
            "ca": str(NEBULA_DIR / "ca.crt"),
            "cert": str(NEBULA_DIR / "host.crt"),
            "key": str(NEBULA_DIR / "host.key"),
        },
        "static_host_map": static_host_map,
        "lighthouse": {"am_lighthouse": False, "hosts": lighthouse_hosts},
        "listen": {"host": "0.0.0.0", "port": 0},
        "punchy": {"punch": True},
        "tun": {"dev": "nebula-guardian", "mtu": 1300},
        "firewall": {
            "outbound": [{"port": "any", "proto": "any", "host": "any"}],
            "inbound": [{"port": "any", "proto": "any", "host": "any"}],
        },
    }
    (NEBULA_DIR / "config.json").write_text(json.dumps(nebula_config, indent=2))

    # Save state for status command
    _save_state(
        {
            "ip": cert["ip"],
            "identity": identity,
            "expires": cert.get("expires"),
        }
    )

    # Start nebula daemon
    cmd = ["nebula", "-config", str(NEBULA_DIR / "config.json")]
    if os.geteuid() != 0:
        cmd = ["sudo"] + cmd

    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    PIDFILE.write_text(str(proc.pid))

    click.echo(f"[OK] Connected ({cert['ip']})")


@nebula.command()
def leave():
    """Disconnect from Nebula network."""
    pid = _is_running()
    if not pid:
        click.echo("Not connected")
        return

    kill_cmd = ["sudo", "kill", str(pid)] if os.geteuid() != 0 else ["kill", str(pid)]
    subprocess.run(kill_cmd, capture_output=True)
    PIDFILE.unlink(missing_ok=True)
    click.echo("[OK] Disconnected")


@nebula.command()
def status():
    """Check Nebula connection status."""
    from .utils import load_config

    pid = _is_running()
    if not pid:
        raise click.ClickException("Not connected. Run: guardian nebula join")

    state = _load_state()
    config = load_config()

    ip = state.get("ip", "?") if state else "?"
    identity = state.get("identity", "?") if state else "?"
    expires = state.get("expires") if state else None

    click.echo(f"Connected as {ip} ({identity})")

    if expires:
        # Parse ISO timestamp and show remaining time
        try:
            from datetime import datetime

            exp_dt = datetime.fromisoformat(expires.replace("Z", "+00:00"))
            now = datetime.now(exp_dt.tzinfo)
            remaining = exp_dt - now
            hours = int(remaining.total_seconds() // 3600)
            minutes = int((remaining.total_seconds() % 3600) // 60)
            if remaining.total_seconds() > 0:
                click.echo(f"Expires: {hours}h {minutes}m")
            else:
                click.echo("Expires: EXPIRED (run: guardian nebula join)")
        except Exception:
            click.echo(f"Expires: {expires}")

    # Check reachability of configured hosts
    click.echo("\nHosts:")
    hosts = config.get("hosts", {})

    for host_type, host_config in hosts.items():
        nebula_ip = host_config.get("nebula_address", LIGHTHOUSE_IPS.get(host_type))
        if not nebula_ip:
            continue

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(2)
        try:
            sock.connect((nebula_ip, 22))
            click.echo(f"  {host_type} ({nebula_ip}): reachable")
        except Exception:
            click.echo(f"  {host_type} ({nebula_ip}): unreachable")
        finally:
            sock.close()
