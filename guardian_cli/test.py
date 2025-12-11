import click
import subprocess
import os
from pathlib import Path
from .utils import load_config, sync_to_guest_vm, remote_execute, sync_nixos_to_remote
from .vm import is_vm_running_and_ready, launch_dev_vm, wait_for_vm_ready, setup_trust_authority_config
from .utils.pane_manager import TabManager, render_zellij_config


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

    config = load_config()

    print("Checking guest VM status...")
    if not is_vm_running_and_ready(config):
        print("Guest VM not ready, launching...")

        sync_nixos_to_remote(config)

        print("Building guest VM (may take a while)...")
        build_failed = False
        stream = remote_execute(
            config, "cd ~/nixos-tdx && nix build -f guest-vm.nix -L -o guest-vm-result 2>&1", streaming=True
        )
        for line in stream:
            if line and "error:" in line.lower():
                build_failed = True
                print(line)
            elif line and not line.startswith(("copying path", "Warning:")):
                print(line)

        if build_failed:
            print("Build failed")
            raise SystemExit(1)

        print("Guest VM built")

        vm_was_launched = launch_dev_vm(config)
        print("Waiting for SSH...")
        wait_for_vm_ready(config, timeout=60)
        print("Guest VM ready")

        if vm_was_launched:
            setup_trust_authority_config(config)
    else:
        print("Guest VM already running")

    print("\nSyncing code...")
    if not sync_to_guest_vm():
        print("Sync failed")
        raise SystemExit(1)

    print("\nRunning cargo test...\n")
    stream = remote_execute(config, "cd /workspace && cargo test", streaming=True, target="192.168.122.10")
    for line in stream:
        print(line)

    print("\nTests completed")


@test.command()
@click.option("--no-tui", is_flag=True, help="Run without TUI")
def integration(no_tui):
    """Run Python integration tests"""
    if not no_tui:
        launch_zellij_ui(
            tab_name="integration-tests", command="python3", args=["-m", "guardian_cli.commands.run_integration_tests"]
        )
        return

    config = load_config()

    print("Syncing code...")
    if not sync_to_guest_vm():
        print("Sync failed")
        raise SystemExit(1)

    print("\nRunning pytest...\n")
    stream = remote_execute(
        config,
        'cd /workspace && python3 -m pytest tests/ -v -k "not test_chaos"',
        streaming=True,
        target="192.168.122.10",
    )
    for line in stream:
        print(line)

    print("\nTests completed")
