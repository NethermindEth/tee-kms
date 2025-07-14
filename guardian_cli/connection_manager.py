"""Simple SSH connection"""

import paramiko


class ConnectionManager:
    def __init__(self, config):
        self.config = config

    def _connect(self):
        """Create SSH connection"""
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        remote = self.config["remote"]
        client.connect(hostname=remote["host"], username=remote["username"], key_filename=remote["ssh_key"], timeout=10)
        return client

    def execute_command(self, command):
        """Execute command"""
        client = self._connect()
        try:
            stdin, stdout, stderr = client.exec_command(command)
            return stdout.read().decode(), stderr.read().decode()
        finally:
            client.close()

    def execute_command_streaming(self, command):
        """Execute command with streaming output"""
        client = self._connect()
        try:
            stdin, stdout, stderr = client.exec_command(command)
            while True:
                line = stdout.readline()
                if not line:
                    break
                if isinstance(line, bytes):
                    yield line.decode().rstrip()
                else:
                    yield line.rstrip()
        finally:
            client.close()


_connection_manager = None


def get_connection_manager(config):
    """Get connection manager singleton"""
    global _connection_manager
    if _connection_manager is None:
        _connection_manager = ConnectionManager(config)
    return _connection_manager
