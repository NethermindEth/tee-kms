import click
import subprocess
import os
from pathlib import Path
from .utils import load_config, sync_to_guest_vm, guest_execute
from .vm import is_vm_running_and_ready, launch_tdx_vm, wait_for_vm_ready


@click.group()
def test():
    """Test execution"""
    pass


def launch_zellij_ui():
    """Launch the zellij TUI for Guardian tests."""
    guardian_cli_dir = Path(__file__).parent
    layout_file = guardian_cli_dir / "guardian-layout.kdl"
    config_file = guardian_cli_dir / "zellij-config.kdl"

    Path("/tmp/guardian_status.txt").unlink(missing_ok=True)

    os.chdir(guardian_cli_dir)
    subprocess.run(["zellij", "--config", str(config_file), "--layout", str(layout_file)])


class SimpleDisplay:
    """Simple display for non-interactive mode."""

    def add_output(self, msg):
        click.echo(msg)

    def set_current_step(self, step_id, msg):
        click.echo(f"[{step_id}] {msg}")

    def clear_current_step(self):
        pass


def run_unit_tests_simple(config):
    """Run unit tests in simple non-interactive mode."""
    from .utils import remote_execute, sync_nixos_tdx_to_remote
    from .vm import setup_trust_authority_config

    display = SimpleDisplay()

    # Check VM
    click.echo("🔍 Checking guest VM status...")
    if not is_vm_running_and_ready(config):
        click.echo("🚀 Guest VM not ready, launching...")

        # Sync nixos-tdx
        display.set_current_step("sync-nixos", "Syncing nixos-tdx to remote host")
        sync_nixos_tdx_to_remote(config)

        # Build VM
        display.set_current_step("build-vm", "Building guest VM image")
        click.echo("🔨 Running nix build (this may take a while)...")

        build_failed = False
        for line in remote_execute(  # type: ignore
            config, "cd ~/nixos-tdx && nix build -f guest-vm.nix -L -o guest-vm-result 2>&1", streaming=True
        ):
            if line and "error:" in line.lower():
                build_failed = True
                click.echo(line)
            elif line and not line.startswith(("copying path", "Warning:")):
                click.echo(line)

        if build_failed:
            click.echo("❌ Nix build failed")
            raise SystemExit(1)

        click.echo("✅ Guest VM image built")

        # Launch VM
        display.set_current_step("launch-vm", "Launching guest VM")
        success, msg = launch_tdx_vm(config)
        if not success:
            click.echo(f"❌ {msg}")
            raise SystemExit(1)

        vm_was_launched = "launched" in msg.lower()
        click.echo(f"✅ {msg}")

        # Wait for SSH
        display.set_current_step("wait-vm", "Waiting for guest VM SSH")
        wait_for_vm_ready(config, timeout=60)
        click.echo("✅ Guest VM ready")

        # Setup Trust Authority
        if vm_was_launched:
            display.set_current_step("trust-authority", "Configuring Trust Authority")
            setup_trust_authority_config(config)
    else:
        click.echo("✅ Guest VM already running")

    # Sync code
    click.echo("\n📦 Syncing code to guest VM...")
    if not sync_to_guest_vm():
        click.echo("❌ Failed to sync code")
        raise SystemExit(1)

    # Run tests
    click.echo("\n🧪 Running cargo test in guest VM...\n")
    for line in guest_execute(config, "cd /workspace && cargo test", streaming=True):  # type: ignore
        click.echo(line)

    click.echo("\n✅ Unit tests completed")


def run_integration_tests_simple(config):
    """Run integration tests in simple non-interactive mode."""
    display = SimpleDisplay()

    # Sync code
    click.echo("📦 Syncing code to guest VM...")
    if not sync_to_guest_vm():
        click.echo("❌ Failed to sync code")
        raise SystemExit(1)

    # Run tests
    click.echo("\n🧪 Running integration tests in guest VM...\n")
    cmd = 'cd /workspace && python3 -m pytest tests/ -v -k "not test_chaos"'
    for line in guest_execute(config, cmd, streaming=True):  # type: ignore
        click.echo(line)

    click.echo("\n✅ Integration tests completed")


@test.command()
@click.option("--no-tui", is_flag=True, help="Run in non-interactive mode (no TUI)")
def unit(no_tui):
    """Run Rust unit tests in TDX test VM"""
    if no_tui:
        config = load_config()
        run_unit_tests_simple(config)
    else:
        launch_zellij_ui()


@test.command()
@click.option("--no-tui", is_flag=True, help="Run in non-interactive mode (no TUI)")
def integration(no_tui):
    """Run Python integration tests against production cluster"""
    if no_tui:
        config = load_config()
        run_integration_tests_simple(config)
    else:
        launch_zellij_ui()
