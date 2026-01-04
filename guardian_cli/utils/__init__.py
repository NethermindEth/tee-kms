"""Guardian CLI utilities for SSH, rsync, and configuration management."""

import shutil
import subprocess
import sys
import time
import yaml
from pathlib import Path
from dataclasses import dataclass
from typing import overload, Literal
from rich.console import Console

# Setup Guardian logging (must be called before creating loggers)
from .logging_handler import setup_guardian_logging

setup_guardian_logging()

# Shared thread-safe console for all Guardian CLI output
# NOTE: Prefer using logging.getLogger("guardian.X") over console for output
# console is kept for backwards compatibility and isolated status rendering
console = Console(log_time=False, log_path=False)

# Constants
CONFIG_PATH = Path.home() / ".guardian" / "config.yaml"
GUEST_VM_IP = "192.168.122.10"

SSH_OPTIONS = [
    "-o",
    "StrictHostKeyChecking=no",
    "-o",
    "UserKnownHostsFile=/dev/null",
    "-o",
    "LogLevel=ERROR",
    "-o",
    "ControlMaster=auto",
    "-o",
    "ControlPath=~/.ssh/guardian-control-%r@%h:%p",
    "-o",
    "ControlPersist=10m",
    "-o",
    "ConnectTimeout=10",
    "-o",
    "ServerAliveInterval=15",
    "-o",
    "ServerAliveCountMax=3",
    "-o",
    "Ciphers=chacha20-poly1305@openssh.com",
]


@dataclass
class SSHResult:
    """Result from a non-streaming SSH command."""

    returncode: int
    stdout: str
    stderr: str
    duration: float


def _get_git_root() -> str:
    """Get the git repository root directory."""
    return subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True
    ).stdout.strip()


def require_tdx_host_ssh(config: dict) -> None:
    """Establish SSH connection to TDX host, triggering pinentry if needed.

    Must be called before concurrent SSH operations to ensure ControlMaster is established.
    Exits on failure.
    """
    import logging

    logger = logging.getLogger("guardian.ssh")

    logger.info("Establishing SSH connection...")
    try:
        result = remote_execute(config, "echo 'SSH OK'", streaming=False, timeout=30, raise_on_nonzero=True)
        if "SSH OK" not in result.stdout:
            logger.error("SSH connection check failed")
            sys.exit(1)
        logger.info("SSH connection established")
    except Exception as e:
        logger.error(f"Cannot establish SSH connection: {e}")
        sys.exit(1)


def require_tunnel(gateway_ip: str = "192.168.122.1", port: int = 22) -> None:
    """Verify sshuttle tunnel is active. Exits with error if not."""
    import socket

    import click

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(2)
    try:
        sock.connect((gateway_ip, port))
    except (socket.timeout, ConnectionRefusedError, OSError):
        raise click.ClickException("Tunnel not running. Start with: guardian tunnel start")
    finally:
        sock.close()


def _build_ssh_cmd(config: dict, target: str | None = None, tty: bool = False) -> list:
    """Build SSH command with common options.

    Args:
        config: Guardian config dict
        target: Optional target IP (uses ProxyJump if provided)
        tty: If True, allocate PTY for interactive sessions (changes local terminal mode)
        interactive: If True, this is an interactive session (implies tty=True)
    """
    remote = config["remote"]
    cmd = ["ssh", "-i", remote["ssh_key"]] + SSH_OPTIONS

    if tty:
        cmd.extend(["-tt"])
    else:
        cmd.extend(["-o", "BatchMode=yes"])

    if target:
        cmd.extend(["-o", f"ProxyJump={remote['username']}@{remote['host']}", f"root@{target}"])
    else:
        port = remote.get("port", 22)
        if port != 22:
            cmd.extend(["-p", str(port)])
        cmd.append(f"{remote['username']}@{remote['host']}")

    return cmd


def _build_rsync_ssh_opts(config: dict, proxy_jump: str | None = None) -> str:
    """Build SSH options string for rsync -e flag."""
    remote = config["remote"]
    opts = [f"-i {remote['ssh_key']}", "-o StrictHostKeyChecking=no", "-o UserKnownHostsFile=/dev/null"]
    if proxy_jump:
        opts.append(f"-o ProxyJump={proxy_jump}")
    return " ".join(opts)


@overload
def remote_execute(
    config: dict,
    command: str,
    streaming: Literal[True],
    timeout: int | None = 300,
    target: str | None = None,
    raise_on_nonzero: bool = True,
    allocate_tty: bool = False,
    script_mode: bool = False,
) -> int: ...


@overload
def remote_execute(
    config: dict,
    command: str,
    streaming: Literal[False],
    timeout: int | None = 300,
    target: str | None = None,
    raise_on_nonzero: bool = True,
    allocate_tty: bool = False,
    script_mode: bool = False,
) -> SSHResult: ...


def remote_execute(
    config: dict,
    command: str,
    streaming: bool = True,
    timeout: int | None = 300,
    target: str | None = None,
    raise_on_nonzero: bool = True,
    allocate_tty: bool = False,
    script_mode: bool = False,
) -> SSHResult | int:
    """Execute command via SSH.

    Args:
        config: Guardian config dict
        command: Shell command to execute (or multi-line script if script_mode=True)
        streaming: If True, stream to terminal. If False, capture output.
        timeout: Command timeout in seconds (None = no timeout, useful for interactive sessions)
        target: Optional target IP (uses ProxyJump to reach VM)
        raise_on_nonzero: If True, raise on non-zero exit code
        allocate_tty: If True, allocate PTY for interactive sessions
        script_mode: If True, pipe command as script via stdin (preserves newlines)

    Returns:
        int (exit code) if streaming=True, SSHResult if streaming=False

    Note:
        For colored output without PTY, use FORCE_COLOR=1 or --color=always
        in the command itself. PTY allocation (-t) is only used for interactive
        sessions as it puts the local terminal in raw mode.

        Use script_mode=True for multi-line bash scripts to preserve newlines.

        Set timeout=None for long-running interactive commands (like tail -f).
    """
    start = time.time()
    ssh_cmd = _build_ssh_cmd(config, target, tty=allocate_tty)

    if script_mode:
        # Pipe multi-line script via stdin to preserve newlines
        ssh_cmd.extend(["bash", "-s"])
    else:
        # Append command as argument (traditional mode)
        ssh_cmd.append(command)

    if streaming:
        # Stream directly to terminal without PTY
        # Remote commands should use --color=always or FORCE_COLOR=1 for colors
        if script_mode:
            result = subprocess.run(ssh_cmd, input=command, text=True, timeout=timeout)
        else:
            # Pass timeout=None for no timeout (important for interactive sessions)
            result = subprocess.run(ssh_cmd, timeout=timeout)
        if raise_on_nonzero and result.returncode != 0:
            raise RuntimeError(f"Command failed with exit code {result.returncode}")
        return result.returncode
    else:
        if script_mode:
            result = subprocess.run(ssh_cmd, input=command, capture_output=True, text=True, timeout=timeout)
        else:
            result = subprocess.run(ssh_cmd, capture_output=True, text=True, timeout=timeout)
        ssh_result = SSHResult(
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            duration=time.time() - start,
        )
        if raise_on_nonzero and ssh_result.returncode != 0:
            raise RuntimeError(f"Command failed: {ssh_result.stderr or ssh_result.stdout}")
        return ssh_result


def build_shell_wrapper(initial_command: str, working_dir: str | None = None, shell: str = "bash") -> str:
    """Build shell wrapper that runs initial command then drops to shell.

    Args:
        initial_command: Command to run initially
        working_dir: Optional working directory
        shell: Shell to use (default: bash)

    Returns:
        Shell command string that runs command then exec's shell
    """
    cd_part = f"cd {working_dir} && " if working_dir else ""
    escaped_cmd = initial_command.replace("'", "'\"'\"'")
    separator = "─" * 42

    return f"""{shell} -c '
echo "{separator}"
echo "Running: {escaped_cmd}"
echo "Press Ctrl+C to stop and return to shell"
echo "{separator}"
{cd_part}{initial_command}
echo ""
echo "Command exited. Dropping to shell..."
exec {shell}
'"""


def sync_to_guest_vm(config: dict | None = None):
    """Sync local workspace to guest VM via ProxyJump.

    Syncs Rust crates and build files for running cargo tests in the dev VM.
    Does NOT sync Python test files or Docker configs.
    """
    if config is None:
        config = load_config()

    remote = config["remote"]
    git_root = _get_git_root()
    ssh_opts = _build_rsync_ssh_opts(config, proxy_jump=f"{remote['username']}@{remote['host']}")

    rsync_cmd = [
        "rsync",
        "-azv",
        "--delete",
        "-e",
        f"ssh {ssh_opts}",
        "--include=crates/***",
        "--include=Cargo.toml",
        "--include=Cargo.lock",
        "--include=rust-toolchain.toml",
        "--include=flake.nix",
        "--include=flake.lock",
        "--include=.envrc",
        "--exclude=*",
        f"{git_root}/",
        f"root@{GUEST_VM_IP}:/workspace/",
    ]

    subprocess.run(rsync_cmd, timeout=300)


def sync_nixos_to_remote(config: dict) -> None:
    """Sync nixos-tdx directory to remote host."""
    remote = config["remote"]
    nixos_path = Path(_get_git_root()) / "nixos-tdx"

    if not nixos_path.exists():
        raise FileNotFoundError(f"nixos-tdx not found at {nixos_path}")

    ssh_opts = _build_rsync_ssh_opts(config)
    rsync_cmd = [
        "rsync",
        "-azv",
        "--delete",
        "--exclude=logs/",
        "--exclude=*.qcow2",
        "--exclude=result",
        "-e",
        f"ssh {ssh_opts}",
        f"{nixos_path}/",
        f"{remote['username']}@{remote['host']}:~/nixos-tdx/",
    ]

    result = subprocess.run(rsync_cmd)
    if result.returncode != 0:
        raise RuntimeError("Failed to sync nixos-tdx")


def format_table(rows: list, headers: list | None = None) -> str:
    """Format rows as aligned columns for CLI output."""
    if not rows:
        return ""

    all_rows = [headers] + rows if headers else rows
    col_widths = [max(len(str(row[i])) for row in all_rows) for i in range(len(all_rows[0]))]

    return "\n".join("\t".join(str(cell).ljust(col_widths[i]) for i, cell in enumerate(row)) for row in all_rows)


def load_config() -> dict:
    """Load guardian config from ~/.guardian/config.yaml.

    If GUARDIAN_PARALLEL is set, appends '-parallel-N' to the workspace path.
    This enables multiple worktrees to run tests in parallel without conflicts.
    """
    import os

    if not CONFIG_PATH.exists():
        return {}
    try:
        with open(CONFIG_PATH) as f:
            config = yaml.safe_load(f) or {}
    except Exception:
        return {}

    # Apply parallel workspace suffix if set
    parallel_id = os.environ.get("GUARDIAN_PARALLEL")
    if parallel_id and "paths" in config and "workspace" in config["paths"]:
        config["paths"]["workspace"] = f"{config['paths']['workspace']}-parallel-{parallel_id}"

    return config


def save_config(config: dict) -> None:
    """Save guardian config to ~/.guardian/config.yaml."""
    CONFIG_PATH.parent.mkdir(exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        yaml.dump(config, f, default_flow_style=False)


# Keep old name for compatibility
def _get_ssh_options_string(config: dict, proxy_jump: str | None = None) -> str:
    """Alias for _build_rsync_ssh_opts for backward compatibility."""
    return _build_rsync_ssh_opts(config, proxy_jump)
