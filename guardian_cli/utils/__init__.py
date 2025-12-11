"""Guardian CLI utilities for SSH, rsync, and configuration management."""

import shutil
import subprocess
import sys
import time
import yaml
from pathlib import Path
from dataclasses import dataclass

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


def _build_ssh_cmd(config: dict, target: str | None = None, tty: bool = False) -> list:
    """Build SSH command with common options.

    Args:
        config: Guardian config dict
        target: Optional target IP (uses ProxyJump if provided)
        tty: If True, allocate PTY for interactive/colored output
    """
    remote = config["remote"]
    cmd = ["ssh", "-i", remote["ssh_key"]] + SSH_OPTIONS

    if tty:
        if sys.stdout.isatty():
            # Real terminal: use colors and pass terminal dimensions for progress bars
            cols, lines = shutil.get_terminal_size(fallback=(120, 24))
            cmd.extend(["-tt", "-o", f"SetEnv=TERM=xterm-256color COLUMNS={cols} LINES={lines}"])
        else:
            # CI/piped: use dumb terminal to disable progress bars gracefully
            cmd.extend(["-tt", "-o", "SetEnv=TERM=dumb"])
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


def remote_execute(
    config: dict,
    command: str,
    streaming: bool = True,
    timeout: int = 300,
    target: str | None = None,
    raise_on_nonzero: bool = False,
) -> SSHResult | int:
    """Execute command via SSH.

    Args:
        config: Guardian config dict
        command: Shell command to execute
        streaming: If True, stream to terminal (colors work). If False, capture output.
        timeout: Command timeout in seconds
        target: Optional target IP (uses ProxyJump to reach VM)
        raise_on_nonzero: If True, raise on non-zero exit code

    Returns:
        int (exit code) if streaming=True, SSHResult if streaming=False
    """
    start = time.time()
    ssh_cmd = _build_ssh_cmd(config, target, tty=streaming)
    ssh_cmd.append(command)

    if streaming:
        # Stream directly to terminal - colors and PTY work automatically
        result = subprocess.run(ssh_cmd, timeout=timeout)
        if raise_on_nonzero and result.returncode != 0:
            raise RuntimeError(f"Command failed with exit code {result.returncode}")
        return result.returncode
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


def sync_to_guest_vm(config: dict | None = None) -> bool:
    """Sync local workspace to guest VM via ProxyJump."""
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
        "--include=tests/***",
        "--include=Cargo.toml",
        "--include=Cargo.lock",
        "--include=rust-toolchain.toml",
        "--include=pyproject.toml",
        "--include=flake.nix",
        "--include=flake.lock",
        "--include=.envrc",
        "--exclude=*",
        f"{git_root}/",
        f"root@{GUEST_VM_IP}:/workspace/",
    ]

    result = subprocess.run(rsync_cmd, timeout=300)
    return result.returncode == 0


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
    """Load guardian config from ~/.guardian/config.yaml."""
    if not CONFIG_PATH.exists():
        return {}
    try:
        with open(CONFIG_PATH) as f:
            return yaml.safe_load(f) or {}
    except Exception:
        return {}


def save_config(config: dict) -> None:
    """Save guardian config to ~/.guardian/config.yaml."""
    CONFIG_PATH.parent.mkdir(exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        yaml.dump(config, f, default_flow_style=False)


# Keep old name for compatibility
def _get_ssh_options_string(config: dict, proxy_jump: str | None = None) -> str:
    """Alias for _build_rsync_ssh_opts for backward compatibility."""
    return _build_rsync_ssh_opts(config, proxy_jump)
