"""Optimized SSH connection manager with daemon-based connection pooling"""

import threading
import time
import weakref
import os
from datetime import datetime
from contextlib import contextmanager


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
        if log_file_path:
            os.makedirs(os.path.dirname(log_file_path), exist_ok=True)
            self.log_file = open(log_file_path, "w", encoding="utf-8")
            self._write_header()

    def _write_header(self):
        """Write log file header"""
        if self.log_file:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.log_file.write(f"=== Guardian CLI Log - {timestamp} ===\n")
            self.log_file.flush()

    def log_line(self, line):
        """Log a line to file with timestamp"""
        if self.log_file:
            timestamp = datetime.now().strftime("%H:%M:%S")
            # Remove rich markup for clean log file
            clean_line = line.replace("[red]", "").replace("[/red]", "")
            self.log_file.write(f"[{timestamp}] {clean_line}\n")
            self.log_file.flush()

    def log_command_start(self, command):
        """Log command execution start"""
        if self.log_file:
            timestamp = datetime.now().strftime("%H:%M:%S")
            self.log_file.write(f"\n[{timestamp}] COMMAND START: {command}\n")
            self.log_file.write("-" * 80 + "\n")
            self.log_file.flush()

    def log_command_end(self, exit_code=None):
        """Log command execution end"""
        if self.log_file:
            timestamp = datetime.now().strftime("%H:%M:%S")
            self.log_file.write("-" * 80 + "\n")
            if exit_code is not None:
                self.log_file.write(f"[{timestamp}] COMMAND END: Exit code {exit_code}\n\n")
            else:
                self.log_file.write(f"[{timestamp}] COMMAND END\n\n")
            self.log_file.flush()

    def close(self):
        """Close log file"""
        if self.log_file:
            self.log_file.close()
            self.log_file = None


class PooledSSHConnection:
    """SSH connection that uses daemon for persistence"""

    def __init__(self, config):
        self.config = config
        self.client = None
        self.last_used = 0
        self.lock = threading.RLock()
        self.is_connected = False
        self.daemon_client = None

    def connect(self):
        """Establish SSH connection via daemon"""
        # ruff: noqa: E402
        import paramiko
        from .daemon.client import get_daemon_client

        if self.daemon_client is None:
            self.daemon_client = get_daemon_client()

        remote = self.config["remote"]

        try:
            # Get connection info from daemon
            response = self.daemon_client.get_connection_info(
                host=remote["host"], username=remote["username"], ssh_key=remote["ssh_key"], port=remote.get("port", 22)
            )

            if not response["success"]:
                raise ConnectionError(f"Daemon connection failed: {response['error']}")

            # Create our own paramiko client to the same host
            # The daemon maintains the persistent connection, we create a multiplexed one
            if self.client:
                self.client.close()

            self.client = paramiko.SSHClient()
            self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

            self.client.connect(
                hostname=remote["host"],
                username=remote["username"],
                key_filename=remote["ssh_key"],
                port=remote.get("port", 22),
                timeout=5,  # Faster timeout since daemon warmed the connection
                compress=True,
                look_for_keys=True,
                allow_agent=True,
                banner_timeout=5,
                auth_timeout=5,
            )

            self.is_connected = True
            self.last_used = time.time()

        except Exception as e:
            raise ConnectionError(f"Cannot connect to {remote['host']}: {e}")

    def is_alive(self):
        """Check if connection is still alive"""
        if not self.client or not self.is_connected:
            return False

        try:
            # Quick transport check
            transport = self.client.get_transport()
            return transport and transport.is_active()
        except:
            return False

    def execute_command(self, command):
        """Execute command with automatic reconnection"""
        with self.lock:
            if not self.is_alive():
                self.connect()

            try:
                stdin, stdout, stderr = self.client.exec_command(command, timeout=30)
                self.last_used = time.time()
                return stdout.read().decode(), stderr.read().decode()
            except Exception as e:
                # Connection might be stale, try once more
                self.is_connected = False
                self.connect()
                stdin, stdout, stderr = self.client.exec_command(command, timeout=30)
                self.last_used = time.time()
                return stdout.read().decode(), stderr.read().decode()

    def _stream_command_output(self, stdout, stderr, logger=None):
        """Helper method to stream command output with better real-time handling"""
        # Set shorter timeout for more responsive UI updates
        stdout.channel.settimeout(0.05)
        stderr.channel.settimeout(0.05)

        last_heartbeat = time.time()
        heartbeat_interval = 0.5  # Send heartbeat every 500ms during silent periods

        while True:
            output_received = False

            try:
                # Try to read stdout with small timeout for responsiveness
                line = stdout.readline()
                if line:
                    if isinstance(line, bytes):
                        output_line = line.decode().rstrip()
                    else:
                        output_line = line.rstrip()

                    if logger:
                        logger.write(output_line)
                    yield output_line
                    output_received = True
                    last_heartbeat = time.time()
                    continue

                # Also check stderr for error output
                try:
                    error_line = stderr.readline()
                    if error_line:
                        if isinstance(error_line, bytes):
                            error_output = f"[red]ERROR: {error_line.decode().rstrip()}[/red]"
                        else:
                            error_output = f"[red]ERROR: {error_line.rstrip()}[/red]"

                        if logger:
                            logger.write(error_output)
                        yield error_output
                        output_received = True
                        last_heartbeat = time.time()
                        continue
                except Exception:
                    pass

                # Send heartbeat if no output for a while to keep UI responsive
                current_time = time.time()
                if not output_received and (current_time - last_heartbeat) >= heartbeat_interval:
                    yield None  # Heartbeat signal
                    last_heartbeat = current_time

                # Check if command is still running
                if stdout.channel.exit_status_ready():
                    break

            except Exception:
                # Timeout or other non-fatal error, continue
                if stdout.channel.exit_status_ready():
                    break

                # Still send heartbeat during timeouts
                current_time = time.time()
                if (current_time - last_heartbeat) >= heartbeat_interval:
                    yield None  # Heartbeat signal
                    last_heartbeat = current_time
                continue

    def execute_command_streaming(self, command, logger=None):
        """Execute command with streaming output and automatic reconnection"""
        with self.lock:
            if not self.is_alive():
                self.connect()

            if logger:
                logger.write(f"COMMAND START: {command}")
                logger.write("-" * 60)

            try:
                stdin, stdout, stderr = self.client.exec_command(command, timeout=600, bufsize=0)
                self.last_used = time.time()

                yield from self._stream_command_output(stdout, stderr, logger)

                exit_code = stdout.channel.recv_exit_status()
                if logger:
                    logger.write("-" * 60)
                    logger.write(f"COMMAND END: Exit code {exit_code}")

                if exit_code != 0:
                    error_output = stderr.read().decode()
                    raise Exception(f"Command failed with exit code {exit_code}: {error_output}")

            except Exception as e:
                # Connection might be stale, try once more
                self.is_connected = False
                self.connect()
                stdin, stdout, stderr = self.client.exec_command(command, timeout=600, bufsize=0)
                self.last_used = time.time()

                yield from self._stream_command_output(stdout, stderr, logger)

                exit_code = stdout.channel.recv_exit_status()
                if logger:
                    logger.write("-" * 60)
                    logger.write(f"COMMAND END: Exit code {exit_code}")

                if exit_code != 0:
                    error_output = stderr.read().decode()
                    raise Exception(f"Command failed with exit code {exit_code}: {error_output}")

    def close(self):
        """Close connection"""
        with self.lock:
            if self.client:
                try:
                    self.client.close()
                except:
                    pass
                self.client = None
                self.is_connected = False


class ConnectionPool:
    """Thread-safe SSH connection pool"""

    def __init__(self, config, max_connections=3, connection_timeout=300):
        self.config = config
        self.max_connections = max_connections
        self.connection_timeout = connection_timeout
        self.pool = []
        self.lock = threading.RLock()
        self.local = threading.local()

        # Cleanup thread for stale connections
        self._cleanup_thread = threading.Thread(target=self._cleanup_stale_connections, daemon=True)
        self._cleanup_thread.start()

    def _cleanup_stale_connections(self):
        """Background cleanup of stale connections"""
        while True:
            time.sleep(60)  # Check every minute
            current_time = time.time()

            with self.lock:
                active_connections = []
                for conn in self.pool:
                    if (current_time - conn.last_used) > self.connection_timeout or not conn.is_alive():
                        conn.close()
                    else:
                        active_connections.append(conn)
                self.pool = active_connections

    @contextmanager
    def get_connection(self):
        """Get a connection from the pool (context manager)"""
        connection = None

        # Try to get thread-local connection first
        if hasattr(self.local, "connection") and self.local.connection.is_alive():
            yield self.local.connection
            return

        with self.lock:
            # Try to reuse an existing connection
            for conn in self.pool:
                if conn.is_alive():
                    connection = conn
                    self.pool.remove(conn)
                    break

            # Create new connection if needed
            if not connection:
                if len(self.pool) < self.max_connections:
                    connection = PooledSSHConnection(self.config)
                else:
                    # Reuse oldest connection
                    connection = self.pool.pop(0)

        try:
            # Store in thread-local storage for reuse
            self.local.connection = connection
            yield connection
        finally:
            # Return connection to pool
            with self.lock:
                if connection.is_alive() and len(self.pool) < self.max_connections:
                    self.pool.append(connection)
                else:
                    connection.close()


class ConnectionManager:
    """Optimized connection manager with pooling"""

    def __init__(self, config):
        self.config = config
        self.pool = ConnectionPool(config)

    def execute_command(self, command):
        """Execute command using pooled connection"""
        with self.pool.get_connection() as conn:
            return conn.execute_command(command)

    def execute_command_streaming(self, command, logger=None):
        """Execute command with streaming output using pooled connection"""
        with self.pool.get_connection() as conn:
            yield from conn.execute_command_streaming(command, logger)


# Global connection manager with proper cleanup
_connection_manager = None
_connection_manager_refs = weakref.WeakSet()


def get_connection_manager(config):
    """Get connection manager singleton with proper lifecycle"""
    global _connection_manager
    if _connection_manager is None:
        _connection_manager = ConnectionManager(config)
        _connection_manager_refs.add(_connection_manager)
    return _connection_manager


def cleanup_connections():
    """Cleanup all connection managers (for testing/shutdown)"""
    global _connection_manager
    for manager in _connection_manager_refs:
        if hasattr(manager, "pool"):
            with manager.pool.lock:
                for conn in manager.pool.pool:
                    conn.close()
                manager.pool.pool.clear()
    _connection_manager = None
