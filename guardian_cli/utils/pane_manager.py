"""
Modular tab management for Guardian CLI with Zellij.
Handles spawning, tracking, and switching between multiple tabs via Unix socket IPC.
Includes Zellij layout rendering utilities.
Ephemeral - state lives only during process lifetime.
"""

import subprocess
import threading
import socket
import json
import os
from pathlib import Path
from typing import List


SOCKET_PATH = "/tmp/guardian_control.sock"


def render_tab_layout(command: str, args: List[str]) -> str:
    """
    Generate a Zellij tab layout KDL string with status bar + command pane.

    All Guardian tabs follow the same structure:
    - Top pane (9 lines): Status bar reading /tmp/guardian_status.txt
    - Bottom pane (remaining space): Command output

    Args:
        command: Command to run (e.g., "guardian", "python3")
        args: List of arguments (e.g., ["ssh"] or ["-m", "guardian_cli.commands.run_integration_tests"])

    Returns:
        KDL layout string ready to pipe to `zellij action new-tab --layout /dev/stdin`

    Example:
        >>> render_tab_layout("guardian", ["ssh"])
        'layout {\\n    tab split_direction="horizontal" {...}\\n}'
    """
    # Format args for KDL (each arg needs quotes)
    args_list = "\n            ".join(f'args "{arg}"' for arg in args)

    layout = f'''layout {{
    tab split_direction="horizontal" {{
        pane size=9 {{
            command "bash"
            args "-c" "while true; do clear; cat /tmp/guardian_status.txt 2>/dev/null || true; sleep 0.1; done"
        }}
        pane focus=true {{
            command "{command}"
            {args_list}
        }}
    }}
}}'''

    return layout


class PaneManager:
    """
    Manages multiple Zellij tabs and tracks active tab.
    Provides Unix socket server for IPC with switch-tab commands.

    Example usage:
        manager = PaneManager()
        manager.register_tab("Guardian", tab_index=1, is_main=True)
        manager.register_tab("VM-SSH", tab_index=2, layout="vm-ssh-tab.kdl")
        manager.start_control_server()

        # In your rendering loop:
        active_idx = manager.get_active_tab_index()
        tabs = manager.get_tabs_for_display()
    """

    def __init__(self, socket_path=SOCKET_PATH):
        self.tabs = []  # List of {name, tab_index, layout, spawned, is_main}
        self.active_idx = 0
        self.socket_path = socket_path
        self.server_thread = None
        self.running = False
        self.socket_server = None

    def register_tab(self, name, tab_index, command=None, args=None, is_main=False):
        """
        Register a Zellij tab.

        Args:
            name: Display name (e.g. "Guardian", "VM-SSH")
            tab_index: Tab number (1-indexed, for Zellij GoToTab)
            command: Command to run in tab (e.g. "guardian", "python3")
            args: List of command arguments (e.g. ["ssh"] or ["-m", "guardian_cli.commands.run_integration_tests"])
            is_main: Whether this is the main tab (already exists)
        """
        tab = {
            "name": name,
            "tab_index": tab_index,
            "command": command,
            "args": args or [],
            "spawned": is_main,  # Main tab already exists
            "is_main": is_main,
        }
        self.tabs.append(tab)
        if is_main:
            self.active_idx = tab_index - 1  # Convert to 0-indexed

    def spawn_tab(self, tab_index):
        """
        Spawn a Zellij tab dynamically without layout files.

        Args:
            tab_index: Tab number (1-indexed)

        Returns:
            bool: True if spawned successfully, False otherwise
        """
        # Find tab by index
        tab = None
        for t in self.tabs:
            if t["tab_index"] == tab_index:
                tab = t
                break

        if not tab:
            print(f"Tab {tab_index} not registered")
            return False

        # Don't spawn if already spawned
        if tab["spawned"]:
            print(f"Tab {tab_index} ({tab['name']}) already spawned")
            return True

        # Don't spawn if no command
        if not tab["command"]:
            print(f"Tab {tab_index} ({tab['name']}) has no command")
            return False

        try:
            # Generate layout dynamically
            layout_kdl = render_tab_layout(tab["command"], tab["args"])

            # Spawn new tab by piping layout to stdin
            print(f"Spawning tab {tab_index}: {tab['name']}")
            process = subprocess.Popen(
                ["zellij", "action", "new-tab", "--layout", "/dev/stdin", "--name", tab["name"]],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            stdout, stderr = process.communicate(input=layout_kdl)

            if process.returncode == 0:
                tab["spawned"] = True
                print(f"✅ Tab {tab_index} ({tab['name']}) spawned")
                return True
            else:
                print(f"Failed to spawn tab {tab_index}: {stderr}")
                return False

        except Exception as e:
            print(f"Failed to spawn tab {tab_index}: {e}")
            return False

    def switch_to_tab(self, tab_index):
        """
        Switch to a tab (spawn if needed, then switch).

        Args:
            tab_index: Tab number (1-indexed)

        Returns:
            bool: True if switched successfully, False otherwise
        """
        # Find tab by index
        tab = None
        for t in self.tabs:
            if t["tab_index"] == tab_index:
                tab = t
                break

        if not tab:
            print(f"Tab {tab_index} not registered")
            return False

        # Spawn if needed
        if not tab["spawned"]:
            if not self.spawn_tab(tab_index):
                return False

        # Switch to tab
        try:
            subprocess.run(
                ["zellij", "action", "go-to-tab", str(tab_index)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.active_idx = tab_index - 1  # Update active index (0-indexed)
            return True

        except subprocess.CalledProcessError as e:
            print(f"Failed to switch to tab {tab_index}: {e}")
            return False

    def get_active_tab_index(self):
        """Get the currently active tab index (0-indexed for display)."""
        return self.active_idx

    def get_tabs_for_display(self):
        """
        Get tabs formatted for status display.

        Returns:
            List of dicts with {name, spawned}
        """
        return [{"name": tab["name"], "spawned": tab["spawned"]} for tab in self.tabs]

    def start_control_server(self):
        """
        Start Unix socket server for IPC.
        Listens for switch-tab commands from guardian CLI.
        """
        # Clean up old socket
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)

        self.running = True
        self.server_thread = threading.Thread(target=self._socket_server_loop, daemon=True)
        self.server_thread.start()
        print(f"Control server started on {self.socket_path}")

    def stop_control_server(self):
        """Stop the socket server."""
        self.running = False
        if self.socket_server:
            self.socket_server.close()
        if self.server_thread:
            self.server_thread.join(timeout=1.0)
        # Clean up socket file
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)

    def _socket_server_loop(self):
        """Background thread that listens for commands on Unix socket."""
        try:
            # Create Unix socket
            self.socket_server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.socket_server.bind(self.socket_path)
            self.socket_server.listen(1)
            self.socket_server.settimeout(1.0)  # 1 second timeout for accept

            while self.running:
                try:
                    conn, _ = self.socket_server.accept()
                    with conn:
                        data = conn.recv(1024)
                        if data:
                            try:
                                message = json.loads(data.decode())
                                self._handle_command(message, conn)
                            except json.JSONDecodeError:
                                response = {"status": "error", "message": "Invalid JSON"}
                                conn.sendall(json.dumps(response).encode())
                except socket.timeout:
                    continue  # Check running flag again

        except Exception as e:
            print(f"Socket server error: {e}")
        finally:
            if self.socket_server:
                self.socket_server.close()

    def _handle_command(self, message, conn):
        """
        Handle command received from socket.

        Args:
            message: Dict with command data
            conn: Socket connection to send response
        """
        action = message.get("action")
        tab_index = message.get("tab_index")

        if action == "switch_tab":
            if tab_index is None:
                response = {"status": "error", "message": "Missing tab_index"}
            else:
                success = self.switch_to_tab(tab_index)
                if success:
                    response = {"status": "ok", "message": f"Switched to tab {tab_index}"}
                else:
                    response = {"status": "error", "message": f"Failed to switch to tab {tab_index}"}
        else:
            response = {"status": "error", "message": f"Unknown action: {action}"}

        conn.sendall(json.dumps(response).encode())
