"""
SSH utilities using OpenSSH ControlMaster for high performance
"""

import subprocess
import os
import time
from pathlib import Path
from typing import Optional, Generator, Union
from dataclasses import dataclass
from datetime import datetime


@dataclass
class SSHResult:
    returncode: int
    stdout: str
    stderr: str
    duration: float


class TeeLogger:
    """Simple logger that writes to log file"""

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
        """Write text to log file"""
        if self.log_file:
            try:
                timestamp = datetime.now().strftime("%H:%M:%S")
                # Clean up rich markup
                clean_text = text.replace("[red]", "").replace("[/red]", "").replace("ERROR: ERROR:", "ERROR:")
                self.log_file.write(f"[{timestamp}] {clean_text}\n")
                self.log_file.flush()
            except Exception:
                pass

    def close(self):
        """Close log file"""
        if self.log_file:
            try:
                self.log_file.close()
            except Exception:
                pass
            self.log_file = None


def remote_execute(
    config: dict,
    command: str,
    streaming: bool = False,
    timeout: int = 300
) -> Union[SSHResult, Generator[str, None, int]]:
    """
    Execute command on remote host using SSH ControlMaster.
    
    Args:
        config: Guardian config dict with 'remote' section
        command: Command to execute
        streaming: If True, yields output lines and returns exit code
                  If False, returns SSHResult with all output
    """
    start_time = time.time()
    remote = config["remote"]
    
    host = remote["host"]
    user = remote["username"]
    port = remote.get("port", 22)
    ssh_key = remote["ssh_key"]
    
    # Create socket path
    socket_dir = Path.home() / '.ssh' / 'masters'
    socket_dir.mkdir(exist_ok=True)
    socket_path = socket_dir / f"{user}@{host}-{port}"
    
    # Build SSH command
    ssh_args = [
        'ssh',
        '-o', 'ControlMaster=auto',
        '-o', f'ControlPath={socket_path}',
        '-o', 'ControlPersist=10m',
        '-o', 'ConnectTimeout=10',
        '-o', 'StrictHostKeyChecking=accept-new',
        '-o', 'BatchMode=yes',
        '-o', 'RemoteCommand=none',  # Override any RemoteCommand in SSH config
        '-o', 'RequestTTY=no',       # Override RequestTTY
    ]
    
    if ssh_key:
        ssh_args.extend(['-i', ssh_key])
    if port != 22:
        ssh_args.extend(['-p', str(port)])
    
    ssh_args.extend([f'{user}@{host}', command])
    
    if streaming:
        return _stream_command(ssh_args, timeout)
    else:
        return _run_command(ssh_args, timeout, start_time)


def _run_command(ssh_args, timeout, start_time):
    """Run command and return complete result"""
    result = subprocess.run(ssh_args, capture_output=True, text=True, timeout=timeout)
    return SSHResult(
        returncode=result.returncode,
        stdout=result.stdout,
        stderr=result.stderr,
        duration=time.time() - start_time
    )


def _stream_command(ssh_args, timeout):
    """Stream command output line by line"""
    process = subprocess.Popen(
        ssh_args,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1
    )
    
    # Stream output
    for line in iter(process.stdout.readline, ''):
        if line:
            yield line.rstrip()
    
    # Return exit code
    return process.wait(timeout=timeout)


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