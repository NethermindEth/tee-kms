import subprocess
import os
import time
import yaml
from pathlib import Path
from typing import Generator, Union, Dict, overload, Literal, Optional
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


@overload
def remote_execute(
    config: dict, 
    command: str, 
    streaming: Literal[False] = False, 
    timeout: int = 300
) -> SSHResult: ...

@overload  
def remote_execute(
    config: dict,
    command: str, 
    streaming: Literal[True], 
    timeout: int = 300
) -> Generator[str, None, None]: ...

def remote_execute(
    config: dict, command: str, streaming: bool = False, timeout: int = 300
) -> Union[SSHResult, Generator[str, None, None]]:
    start_time = time.time()
    remote = config["remote"]

    host = remote["host"]
    user = remote["username"]
    port = remote.get("port", 22)
    ssh_key = remote["ssh_key"]

    # Build SSH command with connection multiplexing
    ssh_args = [
        "ssh",
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "BatchMode=yes",
        "-o", "RemoteCommand=none",
        "-o", "ControlMaster=auto",
        "-o", "ControlPath=~/.ssh/guardian-control-%r@%h:%p",
        "-o", "ControlPersist=10m",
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
    
    try:
        if process.stdout:
            for line in iter(process.stdout.readline, ""):
                if line:
                    yield line.rstrip()
    finally:
        process.wait(timeout=timeout)


def get_ssh_control_options():
    """Get SSH ControlMaster options for connection multiplexing"""
    return [
        "-o", "ControlMaster=auto",
        "-o", "ControlPath=~/.ssh/guardian-control-%r@%h:%p",
        "-o", "ControlPersist=10m",
    ]


def build_guest_ssh_command(config: dict, command: str, interactive: bool = False) -> list:
    """Build SSH command to connect to guest VM via ProxyJump with multiplexing"""
    remote = config["remote"]
    
    ssh_args = ["ssh"]
    ssh_args.extend(["-i", remote["ssh_key"]])
    ssh_args.extend(["-o", "StrictHostKeyChecking=no"])
    ssh_args.extend(["-o", "UserKnownHostsFile=/dev/null"])
    ssh_args.extend(get_ssh_control_options())
    ssh_args.extend(["-o", f"ProxyJump={remote['username']}@{remote['host']}"])
    ssh_args.extend(["-p", "2222"])
    
    if interactive:
        ssh_args.append("-t")
    
    ssh_args.append("root@localhost")
    ssh_args.append(command)
    
    return ssh_args


def guest_execute(config: dict, command: str, streaming: bool = False, timeout: int = 300) -> Union[SSHResult, Generator[str, None, None]]:
    """Execute command in guest VM via ProxyJump"""
    start_time = time.time()
    ssh_args = build_guest_ssh_command(config, command)
    
    if streaming:
        return _stream_command(ssh_args, timeout)
    else:
        return _run_command(ssh_args, timeout, start_time)


def remote_interactive_ssh(config: dict, target_command: Optional[str] = None):
    """Interactive SSH to guest VM through ProxyJump"""
    remote = config["remote"]
    
    ssh_cmd = ["ssh"]
    ssh_cmd.extend(["-i", remote["ssh_key"]])
    ssh_cmd.extend(["-o", "StrictHostKeyChecking=no"])
    ssh_cmd.extend(get_ssh_control_options())
    ssh_cmd.extend(["-o", f"ProxyJump={remote['username']}@{remote['host']}"])
    ssh_cmd.extend(["-p", "2222"])
    ssh_cmd.append("-t")
    ssh_cmd.append("root@localhost")
    
    if target_command:
        ssh_cmd.append(target_command)
    
    return subprocess.run(ssh_cmd)


def sync_to_guest_vm(display):
    """Sync local workspace directly to guest VM via ProxyJump"""
    import subprocess
    config = load_config()
    remote = config["remote"]
    
    try:
        display.add_output("📤 Syncing to guest VM via ProxyJump...")
        
        rsync_cmd = f"""
        rsync -avz --delete \
          -e "ssh -i {remote['ssh_key']} -o StrictHostKeyChecking=no -o ControlMaster=auto -o ControlPath=~/.ssh/guardian-control-%r@%h:%p -o ControlPersist=10m -o ProxyJump={remote['username']}@{remote['host']} -p 2222" \
          --include='crates/***' \
          --include='tests/***' \
          --include='Cargo.toml' \
          --include='Cargo.lock' \
          --include='rust-toolchain.toml' \
          --include='pyproject.toml' \
          --exclude='*' \
          ./ root@localhost:/workspace/ 2>&1 | sed 's/^/[dim]/' | sed 's|$|[/dim]|'
        """
        
        process = subprocess.Popen(
            rsync_cmd,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1
        )
        
        assert process.stdout is not None
        for line in iter(process.stdout.readline, ""):
            if line:
                display.add_output(line.rstrip())
        
        process.wait(timeout=300)
        
        if process.returncode != 0:
            display.add_output(f"❌ Sync failed")
            return False
        
        display.add_output("✅ Code synced to guest VM")
        return True
        
    except subprocess.TimeoutExpired:
        display.add_output("❌ Sync timeout")
        return False
    except Exception as e:
        display.add_output(f"❌ Sync failed: {e}")
        return False


def sync_nixos_tdx_to_remote(display, config):
    """Sync nixos-tdx directory to remote host"""
    import subprocess
    remote = config["remote"]
    
    display.add_output("📤 Syncing nixos-tdx to remote host...")
    
    rsync_cmd = f"""
    rsync -avz --delete \
      --exclude result* --exclude guest-vm-result \
      -e "ssh -i {remote['ssh_key']}" \
      ./nixos-tdx/ {remote['username']}@{remote['host']}:~/nixos-tdx/ 2>&1 | sed 's/^/[dim]/' | sed 's|$|[/dim]|'
    """
    
    process = subprocess.Popen(
        rsync_cmd,
        shell=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1
    )
    
    assert process.stdout is not None
    for line in iter(process.stdout.readline, ""):
        if line:
            display.add_output(line.rstrip())
    
    process.wait(timeout=300)
    
    if process.returncode != 0:
        raise Exception("Sync failed")
    
    display.add_output("✅ nixos-tdx synced")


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
