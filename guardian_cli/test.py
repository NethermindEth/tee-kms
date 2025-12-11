import click
import subprocess
import sys
import socket
import os
from pathlib import Path
from .utils.pane_manager import TabManager, render_zellij_config

SOCKET_PATH = "/tmp/guardian_control.sock"


@click.group()
def test():
    pass


def launch_zellij_ui(tab_name: str, command: str, args: list):
    """
    Launch Zellij with dynamically generated config and layout.

    Args:
        tab_name: Name of the initial tab (e.g. "unit-tests")
        command: Command to run (e.g. "python3")
        args: Command arguments (e.g. ["-m", "guardian_cli.commands.run_unit_tests"])
    """

    # Check if the communication socket is active
    if os.path.exists(SOCKET_PATH):
        try:
            test_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            test_sock.settimeout(0.5)
            test_sock.connect(SOCKET_PATH)
            test_sock.close()
            print("Another Guardian Test Session is active. Please wait for it to complete.")
            return
        except (socket.error, socket.timeout, FileNotFoundError):
            pass  # Socket exists but not active, safe to proceed

    # Clean up old status file
    Path("/tmp/guardian_status.txt").unlink(missing_ok=True)

    # Create TabManager and register initial tab
    manager = TabManager()
    manager.register_tab(name=tab_name.title(), tab_index=1, command=command, args=args, is_main=True)

    # Render config and layout dynamically
    config_kdl = render_zellij_config()
    layout_kdl = manager.render_initial_layout(tab_name)

    # Write both config and layout to /tmp (ephemeral, cleaned on reboot)
    config_path = "/tmp/guardian_zellij_config.kdl"
    layout_path = "/tmp/guardian_zellij_layout.kdl"
    Path(config_path).write_text(config_kdl)
    Path(layout_path).write_text(layout_kdl)

    try:
        # Launch Zellij with both files (no stdin piping needed)
        subprocess.run(["zellij", "--config", config_path, "--layout", layout_path])
    finally:
        # Clean up files after Zellij exits
        Path(config_path).unlink(missing_ok=True)
        Path(layout_path).unlink(missing_ok=True)


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
def unit(no_tui):
    """Run Rust unit tests in guest VM"""
    if not no_tui:
        launch_zellij_ui(tab_name="unit-tests", command="python3", args=["-m", "guardian_cli.commands.run_unit_tests"])
        return

    # Non-interactive mode: run the main() function directly
    from guardian_cli.commands.run_unit_tests import main as run_unit_tests

    raise SystemExit(run_unit_tests())


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
def integration(no_tui):
    """Run integration tests with 5-node test cluster"""
    if no_tui is False:
        launch_zellij_ui(
            tab_name="integration-tests", command="python3", args=["-m", "guardian_cli.commands.run_integration_tests"]
        )
        return

    # Non-interactive mode: run the main() function directly
    from guardian_cli.commands.run_integration_tests import main as run_tests

    raise SystemExit(run_tests())
