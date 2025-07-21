import subprocess
import os
import time
import yaml
from pathlib import Path
from typing import Generator, Union, Dict
from dataclasses import dataclass
from datetime import datetime


@dataclass
class SSHResult:
    returncode: int
    stdout: str
    stderr: str
    duration: float


class TeeLogger:
    def __init__(self, log_file_path=None):
        self.log_file_path = log_file_path
        self.log_file = None

        if log_file_path:
            try:
                os.makedirs(os.path.dirname(log_file_path), exist_ok=True)
                self.log_file = open(log_file_path, "w", encoding="utf-8")
                timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self.log_file.write(f"=== Guardian CLI Log - {timestamp} ===\n\n")
                self.log_file.flush()
            except Exception as e:
                print(f"Warning: Could not create log file {log_file_path}: {e}")
                self.log_file = None

    def write(self, text):
        if self.log_file:
            try:
                timestamp = datetime.now().strftime("%H:%M:%S")
                clean_text = text.replace("[red]", "").replace("[/red]", "").replace("ERROR: ERROR:", "ERROR:")
                self.log_file.write(f"[{timestamp}] {clean_text}\n")
                self.log_file.flush()
            except Exception:
                pass

    def close(self):
        if self.log_file:
            try:
                self.log_file.close()
            except Exception:
                pass
            self.log_file = None


def remote_execute(
    config: dict, command: str, streaming: bool = False, timeout: int = 300
) -> Union[SSHResult, Generator[str, None, int]]:
    start_time = time.time()
    remote = config["remote"]

    host = remote["host"]
    user = remote["username"]
    port = remote.get("port", 22)
    ssh_key = remote["ssh_key"]

    # Create socket path
    socket_dir = Path.home() / ".ssh" / "masters"
    socket_dir.mkdir(exist_ok=True)
    socket_path = socket_dir / f"{user}@{host}-{port}"

    # Build SSH command
    ssh_args = [
        "ssh",
        "-o",
        "ControlMaster=auto",
        "-o",
        f"ControlPath={socket_path}",
        "-o",
        "ControlPersist=10m",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "BatchMode=yes",
        "-o",
        "RemoteCommand=none",  # Override any RemoteCommand in SSH config
        "-o",
        "RequestTTY=no",  # Override RequestTTY
    ]

    if ssh_key:
        ssh_args.extend(["-i", ssh_key])
    if port != 22:
        ssh_args.extend(["-p", str(port)])

    ssh_args.extend([f"{user}@{host}", command])

    if streaming:
        return _stream_command(ssh_args, timeout)
    else:
        return _run_command(ssh_args, timeout, start_time)


def _run_command(ssh_args, timeout, start_time):
    result = subprocess.run(ssh_args, capture_output=True, text=True, timeout=timeout)
    return SSHResult(
        returncode=result.returncode, stdout=result.stdout, stderr=result.stderr, duration=time.time() - start_time
    )


def _stream_command(ssh_args, timeout):
    process = subprocess.Popen(ssh_args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)

    for line in iter(process.stdout.readline, ""):
        if line:
            yield line.rstrip()

    return process.wait(timeout=timeout)


def remote_interactive_ssh(config: dict, target_command: str = None):
    """Interactive SSH - direct connection to VM through ProxyCommand"""
    remote = config["remote"]
    host = remote["host"]
    user = remote["username"]
    port = remote.get("port", 22)
    ssh_key = remote["ssh_key"]

    # Build SSH command with ProxyCommand to tunnel through remote host
    ssh_args = [
        "ssh",
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "UserKnownHostsFile=/dev/null",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "PubkeyAuthentication=no",  # VM disables pubkey auth
        "-o",
        "PasswordAuthentication=yes",  # VM uses password auth
        "-o",
        "PreferredAuthentications=password",  # Force password auth
    ]

    # Request TTY for interactive sessions
    if not target_command:
        ssh_args.extend(["-t"])

    # Add ProxyCommand to tunnel through remote host
    proxy_cmd = f"ssh -i {ssh_key} -o StrictHostKeyChecking=accept-new -W %h:%p {user}@{host}"
    if port != 22:
        proxy_cmd = f"ssh -i {ssh_key} -p {port} -o StrictHostKeyChecking=accept-new -W %h:%p {user}@{host}"

    ssh_args.extend(["-o", f"ProxyCommand={proxy_cmd}"])

    if target_command:
        ssh_args.extend(["root@172.16.0.2", target_command])
    else:
        # Direct interactive session to VM
        ssh_args.append("root@172.16.0.2")

    return subprocess.run(ssh_args)


def sync_current_state(display):
    """Sync current git state to remote host"""
    import subprocess
    import tempfile
    import os

    config = load_config()
    workspace = config["paths"]["workspace"]

    try:
        if subprocess.run(["git", "rev-parse", "--git-dir"], capture_output=True).returncode != 0:
            display.add_output("❌ Not in a git repository", important=True)
            return False

        display.add_output("📊 Checking for local changes...")

        has_changes = bool(
            subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            bundle_path = os.path.join(temp_dir, "sync.bundle")

            if has_changes:
                display.add_output("📦 Creating stash...")
                result = subprocess.run(["git", "stash", "push", "-u", "-m", "sync"], capture_output=True, text=True)
                if result.returncode != 0:
                    return False

                display.add_output("📦 Creating git bundle...")
                result = subprocess.run(
                    ["git", "bundle", "create", bundle_path, "HEAD", "refs/stash"], capture_output=True, text=True
                )

                display.add_output("🔄 Restoring working tree...")
                subprocess.run(["git", "stash", "pop"], capture_output=True)
            else:
                display.add_output("📦 Creating git bundle...")
                result = subprocess.run(
                    ["git", "bundle", "create", bundle_path, "HEAD"], capture_output=True, text=True
                )

            if result.returncode != 0:
                display.add_output(f"❌ Bundle creation failed: {result.stderr}", important=True)
                return False

            display.add_output("📤 Transferring bundle to remote host...")

            remote = config["remote"]
            scp_result = subprocess.run(
                [
                    "scp",
                    "-i",
                    remote["ssh_key"],
                    bundle_path,
                    f"{remote['username']}@{remote['host']}:/tmp/sync.bundle",
                ],
                capture_output=True,
            )

            if scp_result.returncode != 0:
                display.add_output("❌ Transfer failed", important=True)
                return False

            display.add_output("🏗️ Initializing remote workspace...")

            init_cmd = f"mkdir -p {workspace} && cd {workspace} && (git status >/dev/null 2>&1 || (git init && git config user.email guardian@localhost && git config user.name Guardian))"
            remote_execute(config, init_cmd)

            if has_changes:
                display.add_output("🔀 Applying changes...")
                apply_cmd = f"""cd {workspace} &&
                    git fetch --force /tmp/sync.bundle HEAD:temp refs/stash:refs/stash &&
                    git reset --hard temp &&
                    git diff refs/stash^1 refs/stash | git apply --whitespace=fix &&
                    rm /tmp/sync.bundle"""
            else:
                display.add_output("🔀 Applying changes...")
                apply_cmd = f"""cd {workspace} &&
                    git fetch --force /tmp/sync.bundle &&
                    git reset --hard FETCH_HEAD &&
                    rm /tmp/sync.bundle"""

            result = remote_execute(config, apply_cmd)
            if result.returncode != 0:
                error_msg = result.stderr or result.stdout or "Unknown error"
                display.add_output(f"❌ Apply failed: {error_msg}", important=True)
                return False

            display.add_output("✅ Sync completed successfully")

            return True

    except subprocess.CalledProcessError as e:
        error_msg = f"❌ Git operation failed: {e}"
        display.add_output(error_msg, important=True)
        return False
    except Exception as e:
        error_msg = f"❌ Sync failed: {e}"
        display.add_output(error_msg, important=True)
        return False


def format_table(rows, headers=None):
    if not rows:
        return ""

    all_rows = []
    if headers:
        all_rows.append(headers)
    all_rows.extend(rows)

    if not all_rows:
        return ""

    num_cols = len(all_rows[0])
    col_widths = [0] * num_cols

    for row in all_rows:
        for i, cell in enumerate(row):
            if i < num_cols:
                col_widths[i] = max(col_widths[i], len(str(cell)))

    formatted_rows = []
    for row in all_rows:
        formatted_cells = []
        for j, cell in enumerate(row):
            if j < num_cols:
                formatted_cells.append(str(cell).ljust(col_widths[j]))
        formatted_rows.append("\t".join(formatted_cells))

    return "\n".join(formatted_rows)


# Simple config management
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
