import subprocess
import time
import yaml
from pathlib import Path
from typing import Generator, Dict, Optional
from dataclasses import dataclass


@dataclass
class SSHResult:
    returncode: int
    stdout: str
    stderr: str
    duration: float


def _build_ssh_cmd(config: dict, target: Optional[str] = None) -> list:
    """Build SSH command with ControlMaster multiplexing.

    Args:
        config: Guardian config dict
        target: Optional target IP address (e.g., "192.168.122.10").
                If None, connects to remote host.
                If IP is provided, connects via ProxyJump to that bridge IP.
    """
    remote = config["remote"]

    base_cmd = [
        "ssh",
        "-i",
        remote["ssh_key"],
        "-o",
        "ConnectTimeout=10",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "UserKnownHostsFile=/dev/null",
        "-o",
        "BatchMode=yes",
        "-o",
        "ControlMaster=auto",
        "-o",
        "ControlPath=~/.ssh/guardian-control-%r@%h:%p",
        "-o",
        "ControlPersist=10m",
    ]

    if target:
        # Connect to bridge network VM via ProxyJump through remote host
        base_cmd.extend(["-o", f"ProxyJump={remote['username']}@{remote['host']}", f"root@{target}"])
    else:
        port = remote.get("port", 22)
        if port != 22:
            base_cmd.extend(["-p", str(port)])
        base_cmd.append(f"{remote['username']}@{remote['host']}")

    return base_cmd


def _stream_ssh(ssh_cmd: list, timeout: int) -> Generator[str, None, None]:
    """Stream SSH command output line by line.

    Handles tools that use \r (carriage return) for progress updates by preserving
    the line ending characters and only yielding the final state before each newline.
    """
    import io

    # Open in binary mode to allow custom newline handling
    process = subprocess.Popen(ssh_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        if process.stdout:
            # Wrap binary stream with TextIOWrapper to control newline handling
            text_stream = io.TextIOWrapper(
                process.stdout,
                encoding="utf-8",
                newline="",  # Preserve \r, don't treat as line separator
                line_buffering=True,
            )

            for line in text_stream:
                if line:
                    # If line contains \r (progress updates), only yield final state
                    if "\r" in line:
                        parts = line.split("\r")
                        # Yield only the last non-empty part (final progress state)
                        final = parts[-1].rstrip("\n")
                        if final.strip():  # Only yield if not just whitespace
                            yield final
                    else:
                        # Normal line without \r, yield as-is
                        yield line.rstrip()
    finally:
        process.wait(timeout=timeout)


def remote_execute(
    config: dict, command: str, streaming: bool = False, timeout: int = 300, target: Optional[str] = None
):
    """Execute command via SSH.

    Args:
        config: Guardian config dict
        command: Shell command to execute
        streaming: If True, returns Generator that yields lines. If False, returns SSHResult.
        timeout: Command timeout in seconds
        target: Optional target IP. If None, runs on remote host. If IP, uses ProxyJump to bridge network.

    Returns:
        SSHResult if streaming=False, Generator if streaming=True
    """
    start_time = time.time()
    ssh_cmd = _build_ssh_cmd(config, target)
    ssh_cmd.append(command)

    if streaming:
        return _stream_ssh(ssh_cmd, timeout)
    else:
        result = subprocess.run(ssh_cmd, capture_output=True, text=True, timeout=timeout)
        return SSHResult(
            returncode=result.returncode, stdout=result.stdout, stderr=result.stderr, duration=time.time() - start_time
        )


def sync_to_guest_vm(config: Optional[dict] = None) -> bool:
    """Sync local workspace to guest VM via ProxyJump rsync."""
    if config is None:
        config = load_config()

    remote = config["remote"]

    try:
        git_root = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True
        ).stdout.strip()

        rsync_cmd = f"""
        rsync -azv --delete \
          -e "ssh -i {remote["ssh_key"]} -o StrictHostKeyChecking=no -o ControlMaster=auto -o ControlPath=~/.ssh/guardian-control-%r@%h:%p -o ControlPersist=10m -o ProxyJump={remote["username"]}@{remote["host"]}" \
          --include='crates/***' \
          --include='tests/***' \
          --include='Cargo.toml' \
          --include='Cargo.lock' \
          --include='rust-toolchain.toml' \
          --include='pyproject.toml' \
          --include='flake.nix' \
          --include='flake.lock' \
          --include='.envrc' \
          --exclude='*' \
          {git_root}/ root@192.168.122.10:/workspace/
        """

        result = subprocess.run(rsync_cmd, shell=True, text=True, timeout=300)
        return result.returncode == 0

    except Exception as e:
        print(f"Sync failed: {e}")
        return False


def sync_nixos_to_remote(config: dict) -> None:
    """Sync nixos-tdx directory to remote host."""
    remote = config["remote"]

    git_root = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True
    ).stdout.strip()

    nixos_path = Path(git_root) / "nixos-tdx"
    if not nixos_path.exists():
        raise Exception(f"nixos-tdx not found at {nixos_path}")

    rsync_cmd = f"""
    rsync -azv --delete \
      --exclude='logs/' \
      --exclude='*.qcow2' \
      --exclude='result' \
      -e "ssh -i {remote["ssh_key"]} -o StrictHostKeyChecking=no" \
      {nixos_path}/ {remote["username"]}@{remote["host"]}:~/nixos-tdx/
    """

    result = subprocess.run(rsync_cmd, shell=True, text=True)

    if result.returncode != 0:
        raise Exception("Failed to sync nixos-tdx")


def format_table(rows, headers=None):
    """Simple column formatting for CLI output."""
    if not rows:
        return ""

    all_rows = [headers] + rows if headers else rows
    col_widths = [max(len(str(row[i])) for row in all_rows) for i in range(len(all_rows[0]))]

    lines = []
    for row in all_rows:
        line = "\t".join(str(cell).ljust(col_widths[i]) for i, cell in enumerate(row))
        lines.append(line)

    return "\n".join(lines)


CONFIG_PATH = Path.home() / ".guardian" / "config.yaml"


def load_config() -> Dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        with open(CONFIG_PATH, "r") as f:
            return yaml.safe_load(f) or {}
    except:
        return {}


def save_config(config: Dict):
    CONFIG_PATH.parent.mkdir(exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        yaml.dump(config, f, default_flow_style=False)
