"""Optimized SSH connection manager with connection pooling"""

import paramiko
import threading
import time
import weakref
from contextlib import contextmanager


class PooledSSHConnection:
    """Wrapper for SSH connection with lifecycle management"""

    def __init__(self, config):
        self.config = config
        self.client = None
        self.last_used = 0
        self.lock = threading.RLock()
        self.is_connected = False

    def connect(self):
        """Establish SSH connection"""
        if self.client:
            self.client.close()

        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        remote = self.config["remote"]
        try:
            self.client.connect(
                hostname=remote["host"],
                username=remote["username"],
                key_filename=remote["ssh_key"],
                timeout=10,  # Reasonable timeout
                compress=True,  # Enable compression for better performance
                look_for_keys=True,  # Allow key discovery
                allow_agent=True,  # Allow SSH agent
                banner_timeout=10,  # Banner timeout
                auth_timeout=10,  # Auth timeout
            )
        except (TimeoutError, OSError) as e:
            raise ConnectionError(
                f"Cannot connect to {remote['host']}: {e}. Check network connectivity and firewall settings."
            )
        self.is_connected = True
        self.last_used = time.time()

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

    def _stream_command_output(self, stdout, stderr):
        """Helper method to stream command output with better real-time handling"""
        # Set non-blocking mode for better real-time output
        stdout.channel.settimeout(0.1)
        stderr.channel.settimeout(0.1)

        while True:
            try:
                # Try to read stdout with small timeout for responsiveness
                line = stdout.readline()
                if line:
                    if isinstance(line, bytes):
                        yield line.decode().rstrip()
                    else:
                        yield line.rstrip()
                    continue

                # Also check stderr for error output
                try:
                    error_line = stderr.readline()
                    if error_line:
                        if isinstance(error_line, bytes):
                            yield f"[red]ERROR: {error_line.decode().rstrip()}[/red]"
                        else:
                            yield f"[red]ERROR: {error_line.rstrip()}[/red]"
                        continue
                except Exception:
                    pass

                # Check if command is still running
                if stdout.channel.exit_status_ready():
                    break

            except Exception:
                # Timeout or other non-fatal error, continue
                if stdout.channel.exit_status_ready():
                    break
                continue

    def execute_command_streaming(self, command):
        """Execute command with streaming output and automatic reconnection"""
        with self.lock:
            if not self.is_alive():
                self.connect()

            try:
                stdin, stdout, stderr = self.client.exec_command(command, timeout=600, bufsize=0)
                self.last_used = time.time()

                yield from self._stream_command_output(stdout, stderr)

                exit_code = stdout.channel.recv_exit_status()
                if exit_code != 0:
                    error_output = stderr.read().decode()
                    raise Exception(f"Command failed with exit code {exit_code}: {error_output}")

            except Exception as e:
                # Connection might be stale, try once more
                self.is_connected = False
                self.connect()
                stdin, stdout, stderr = self.client.exec_command(command, timeout=600, bufsize=0)
                self.last_used = time.time()

                yield from self._stream_command_output(stdout, stderr)

                exit_code = stdout.channel.recv_exit_status()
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

    def execute_command_streaming(self, command):
        """Execute command with streaming output using pooled connection"""
        with self.pool.get_connection() as conn:
            yield from conn.execute_command_streaming(command)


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
