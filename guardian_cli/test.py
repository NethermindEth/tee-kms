import click
import subprocess
import sys
import socket
import os
from pathlib import Path
from .utils.tab_manager import TabManager, render_zellij_config
from .tui import launch_zellij

SOCKET_PATH = "/tmp/guardian_control.sock"


@click.group()
def test():
    pass


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
def unit(no_tui):
    """Run Rust unit tests in guest VM"""
    from guardian_cli.commands.run_unit_tests import main as run_unit_tests

    if no_tui:
        run_unit_tests(launch_tui=False)
    else:
        launch_zellij(tab_name="unit-tests", python_module="guardian_cli.commands.run_unit_tests")


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
def integration(no_tui):
    """Run integration tests with 5-node test cluster"""
    if no_tui is False:
        launch_zellij(
            tab_name="integration-tests",
            python_module="guardian_cli.commands.run_integration_tests",
        )
        return

    # Non-interactive mode: run the main() function directly
    from guardian_cli.commands.run_integration_tests import main as run_tests

    raise SystemExit(run_tests(tui_mode=False))
