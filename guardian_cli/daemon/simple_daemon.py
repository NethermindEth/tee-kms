"""
Simple daemon implementation without python-daemon library
For initial testing and development
"""

import os
import json
import socket
import threading
import signal
import time
import paramiko
import subprocess
import sys
from pathlib import Path
from collections import defaultdict


class SimpleGuardianDaemon:
    def __init__(self):
        self.socket_path = "/tmp/guardian_daemon.sock"
        self.pid_file = Path.home() / ".guardian" / "daemon.pid"

        # SSH connection storage
        self.connections = {}  # "user@host:port" -> paramiko.SSHClient
        self.connection_locks = defaultdict(threading.RLock)
        self.connection_last_used = {}

        # Daemon control
        self.shutdown_event = threading.Event()
        self.server_socket = None
        self._start_time = time.time()

    def start_daemon(self):
        """Start daemon process using subprocess"""
        if self.is_running():
            return False, "Daemon already running"

        try:
            # Start daemon as subprocess
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    """
import sys
sys.path.insert(0, ".")
from guardian_cli.daemon.simple_daemon import SimpleGuardianDaemon
daemon = SimpleGuardianDaemon()
daemon._run_daemon_loop()
""",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            # Wait for daemon to start
            for _ in range(50):  # 5 second timeout
                if self.is_running():
                    return True, "Daemon started"
                time.sleep(0.1)

            return False, "Daemon startup timeout"

        except Exception as e:
            return False, f"Failed to start daemon: {e}"

    def stop_daemon(self):
        """Stop daemon process"""
        if not self.is_running():
            return False, "Daemon not running"

        try:
            # Send shutdown signal via socket
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.connect(self.socket_path)

            request = {"action": "shutdown"}
            client.send(json.dumps(request).encode())
            client.close()

            # Wait for shutdown
            for _ in range(50):  # 5 second timeout
                if not self.is_running():
                    return True, "Daemon stopped"
                time.sleep(0.1)

            return False, "Daemon did not stop gracefully"

        except Exception as e:
            return False, f"Failed to stop daemon: {e}"

    def daemon_status(self):
        """Get daemon status"""
        if not self.is_running():
            return False, "Daemon not running", {}

        try:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(2.0)
            client.connect(self.socket_path)

            request = {"action": "status"}
            client.send(json.dumps(request).encode())
            response = json.loads(client.recv(1024).decode())
            client.close()

            return True, "Daemon running", response

        except Exception as e:
            return False, f"Daemon not responding: {e}", {}

    def is_running(self):
        """Check if daemon is running"""
        return os.path.exists(self.socket_path) and self._test_socket_connection()

    def _test_socket_connection(self):
        """Test if socket is responsive"""
        try:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(1.0)
            client.connect(self.socket_path)
            client.close()
            return True
        except:
            return False

    def _run_daemon_loop(self):
        """Main daemon event loop - runs in subprocess"""
        # Write PID file
        self.pid_file.parent.mkdir(exist_ok=True)
        with open(self.pid_file, "w") as f:
            f.write(str(os.getpid()))

        # Setup signal handlers
        signal.signal(signal.SIGTERM, self._shutdown_handler)
        signal.signal(signal.SIGINT, self._shutdown_handler)

        # Setup socket
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)

        self.server_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server_socket.bind(self.socket_path)
        self.server_socket.listen(10)
        self.server_socket.settimeout(1.0)

        # Start connection cleanup thread
        cleanup_thread = threading.Thread(target=self._connection_cleanup_loop, daemon=True)
        cleanup_thread.start()

        # Main request handling loop
        try:
            while not self.shutdown_event.is_set():
                try:
                    client_socket, _ = self.server_socket.accept()
                    # Handle each client in separate thread
                    client_thread = threading.Thread(
                        target=self._handle_client_request, args=(client_socket,), daemon=True
                    )
                    client_thread.start()

                except socket.timeout:
                    continue  # Check shutdown event
                except Exception:
                    if not self.shutdown_event.is_set():
                        continue
        finally:
            # Cleanup
            self._cleanup_all_connections()
            if self.server_socket:
                self.server_socket.close()
            if os.path.exists(self.socket_path):
                os.unlink(self.socket_path)
            if self.pid_file.exists():
                self.pid_file.unlink()

    def _handle_client_request(self, client_socket):
        """Handle individual client request"""
        try:
            data = client_socket.recv(4096)
            if not data:
                return

            request = json.loads(data.decode())
            action = request.get("action")

            if action == "get_connection":
                response = self._handle_get_connection(request)
            elif action == "status":
                response = self._handle_status_request()
            elif action == "shutdown":
                response = {"success": True}
                self.shutdown_event.set()
            else:
                response = {"success": False, "error": f"Unknown action: {action}"}

            client_socket.send(json.dumps(response).encode())

        except Exception as e:
            error_response = {"success": False, "error": str(e)}
            try:
                client_socket.send(json.dumps(error_response).encode())
            except:
                pass
        finally:
            client_socket.close()

    def _handle_get_connection(self, request):
        """Handle connection request - returns connection info for reuse"""
        host = request["host"]
        username = request["username"]
        ssh_key = request["ssh_key"]
        port = request.get("port", 22)

        conn_key = f"{username}@{host}:{port}"

        # Thread-safe connection management
        with self.connection_locks[conn_key]:
            # Check if we have a live connection
            if conn_key in self.connections:
                conn = self.connections[conn_key]
                if self._is_connection_alive(conn):
                    self.connection_last_used[conn_key] = time.time()
                    return {"success": True, "connection_key": conn_key, "reused": True}
                else:
                    # Clean up dead connection
                    self._cleanup_connection(conn_key)

            # Create new connection
            try:
                client = paramiko.SSHClient()
                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

                # Connection with optimized settings
                client.connect(
                    hostname=host,
                    port=port,
                    username=username,
                    key_filename=ssh_key,
                    timeout=10,
                    compress=True,
                    look_for_keys=True,
                    allow_agent=True,
                    banner_timeout=10,
                    auth_timeout=10,
                )

                self.connections[conn_key] = client
                self.connection_last_used[conn_key] = time.time()

                return {"success": True, "connection_key": conn_key, "reused": False}

            except Exception as e:
                return {"success": False, "error": f"Connection failed: {str(e)}"}

    def _handle_status_request(self):
        """Handle status request"""
        active_connections = sum(1 for conn in self.connections.values() if self._is_connection_alive(conn))

        return {
            "success": True,
            "active_connections": active_connections,
            "total_connections": len(self.connections),
            "uptime": time.time() - self._start_time,
        }

    def _is_connection_alive(self, connection):
        """Check if SSH connection is alive"""
        try:
            transport = connection.get_transport()
            return transport and transport.is_active()
        except:
            return False

    def _cleanup_connection(self, conn_key):
        """Clean up specific connection"""
        if conn_key in self.connections:
            try:
                self.connections[conn_key].close()
            except:
                pass
            del self.connections[conn_key]

        if conn_key in self.connection_last_used:
            del self.connection_last_used[conn_key]

    def _connection_cleanup_loop(self):
        """Periodic cleanup of stale connections"""
        while not self.shutdown_event.is_set():
            time.sleep(60)  # Check every minute

            current_time = time.time()
            stale_connections = []

            for conn_key, last_used in self.connection_last_used.items():
                # Clean up connections unused for 10 minutes
                if current_time - last_used > 600:
                    stale_connections.append(conn_key)
                # Also clean up dead connections
                elif conn_key in self.connections and not self._is_connection_alive(self.connections[conn_key]):
                    stale_connections.append(conn_key)

            for conn_key in stale_connections:
                with self.connection_locks[conn_key]:
                    self._cleanup_connection(conn_key)

    def _cleanup_all_connections(self):
        """Clean up all connections on shutdown"""
        for conn_key in list(self.connections.keys()):
            self._cleanup_connection(conn_key)

    def _shutdown_handler(self, signum, frame):
        """Signal handler for graceful shutdown"""
        self.shutdown_event.set()


# Global daemon instance
_simple_daemon_instance = None


def get_simple_daemon():
    """Get global simple daemon instance"""
    global _simple_daemon_instance
    if _simple_daemon_instance is None:
        _simple_daemon_instance = SimpleGuardianDaemon()
    return _simple_daemon_instance
