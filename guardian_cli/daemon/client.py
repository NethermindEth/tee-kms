"""
Guardian CLI Daemon Client
Handles communication with the daemon for connection requests
"""

import socket
import json
import subprocess
import sys
import time
import os


class DaemonClient:
    def __init__(self):
        self.socket_path = "/tmp/guardian_daemon.sock"
        self.daemon_timeout = 5.0

    def get_connection_info(self, host, username, ssh_key, port=22):
        """Get connection info from daemon"""
        # Ensure daemon is running
        if not self._is_daemon_running():
            success, message = self._start_daemon()
            if not success:
                raise RuntimeError(f"Failed to start daemon: {message}")

        # Request connection from daemon
        try:
            return self._request_connection(host, username, ssh_key, port)
        except (ConnectionRefusedError, FileNotFoundError):
            # Daemon might have died, try to restart once
            success, message = self._start_daemon()
            if not success:
                raise RuntimeError(f"Failed to restart daemon: {message}")
            return self._request_connection(host, username, ssh_key, port)

    def _request_connection(self, host, username, ssh_key, port):
        """Send connection request to daemon"""
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(self.daemon_timeout)

        try:
            client.connect(self.socket_path)

            request = {"action": "get_connection", "host": host, "username": username, "ssh_key": ssh_key, "port": port}

            client.send(json.dumps(request).encode())
            response_data = client.recv(4096)

            if not response_data:
                raise RuntimeError("No response from daemon")

            response = json.loads(response_data.decode())
            return response

        finally:
            client.close()

    def _is_daemon_running(self):
        """Check if daemon is running and responsive"""
        if not os.path.exists(self.socket_path):
            return False

        try:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(1.0)
            client.connect(self.socket_path)

            # Send ping
            request = {"action": "status"}
            client.send(json.dumps(request).encode())
            response = client.recv(1024)
            client.close()

            return bool(response)
        except:
            return False

    def _start_daemon(self):
        """Start daemon process"""
        try:
            # Use simple daemon for now
            from .simple_daemon import get_simple_daemon

            daemon = get_simple_daemon()
            return daemon.start_daemon()

        except Exception as e:
            return False, str(e)


# Global client instance
_daemon_client = None


def get_daemon_client():
    """Get global daemon client"""
    global _daemon_client
    if _daemon_client is None:
        _daemon_client = DaemonClient()
    return _daemon_client
