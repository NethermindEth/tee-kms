import click
from .utils import remote_execute, TeeLogger, load_config, sync_to_guest_vm, sync_nixos_tdx_to_remote, guest_execute
from .textual_display import launch_tui, SimpleDisplay
from .vm import is_vm_running_and_ready, launch_tdx_vm, wait_for_vm_ready


@click.group()
def test():
    """Test execution"""
    pass


def run_unit_tests(display, config):
    """Execute unit tests - works with both TUI and simple display"""
    display.set_current_step("vm_check", "Checking guest VM status")

    if not is_vm_running_and_ready(config):
        display.add_output("🚀 Guest VM not ready, launching...")
        ensure_guest_vm_running(display, config)
    else:
        display.add_output("✅ Guest VM already running")

    display.set_current_step("sync", "Syncing code to guest VM")
    if not sync_to_guest_vm(display):
        display.add_output("❌ Failed to sync code")
        raise Exception("Failed to sync code")

    display.set_current_step("unit_tests", "Running cargo test in guest VM")
    for line in guest_execute(config, "cd /workspace && cargo test", streaming=True):  # type: ignore
        display.add_output(line)
    display.clear_current_step()
    display.add_output("✅ Unit tests completed")


def run_integration_tests(display, config):
    """Execute integration tests - works with both TUI and simple display"""
    display.set_current_step("sync", "Syncing code to guest VM")

    if not sync_to_guest_vm(display):
        display.add_output("❌ Failed to sync code")
        return

    display.set_current_step("integration_tests", "Running integration tests")
    cmd = 'cd /workspace && python3 -m pytest tests/ -v -k "not test_chaos"'
    for line in guest_execute(config, cmd, streaming=True):  # type: ignore
        display.add_output(line)
    display.clear_current_step()
    display.add_output("✅ Integration tests completed")


def ensure_guest_vm_running(display, config):
    """Ensure guest VM is running and ready"""
    display.set_current_step("sync-nixos", "Syncing nixos-tdx to remote host")
    sync_nixos_tdx_to_remote(display, config)

    display.set_current_step("build-vm", "Building guest VM image")
    display.add_output("🔨 Running nix build (this may take a while)...")

    build_failed = False
    for line in remote_execute(
        config, "cd ~/nixos-tdx && nix build -f guest-vm.nix -L -o guest-vm-result 2>&1", streaming=True
    ):
        if line and "error:" in line.lower():
            build_failed = True
            display.add_output(line)
        elif line and not line.startswith(("copying path", "Warning:")):
            display.add_output(f"[dim]{line}[/dim]")

    if build_failed:
        raise Exception("Nix build failed")

    display.add_output("✅ Guest VM image built")

    display.set_current_step("launch-vm", "Launching guest VM")
    success, msg = launch_tdx_vm(config)
    if not success:
        raise Exception(msg)

    vm_was_launched = msg == "Guest VM launched"
    display.add_output(f"✅ {msg}")

    display.set_current_step("wait-vm", "Waiting for guest VM SSH")
    wait_for_vm_ready(display, config, timeout=60)
    display.add_output("✅ Guest VM ready")

    if vm_was_launched:
        from .vm import setup_trust_authority_config

        display.set_current_step("trust-authority", "Configuring Trust Authority")
        setup_trust_authority_config(config, display)
        display.clear_current_step()


@test.command()
@click.option("--no-interactive", is_flag=True, help="Run in non-interactive mode (no TUI)")
def unit(no_interactive):
    """Run Rust unit tests in TDX test VM"""
    config = load_config()
    logger = TeeLogger("logs/guardian_test_unit.log")

    try:
        if no_interactive:
            display = SimpleDisplay(logger)
            run_unit_tests(display, config)
        else:
            display = launch_tui(logger, "guardian test unit")
            with display.live_display() as execute_work:
                execute_work(lambda d: run_unit_tests(d, config))
    finally:
        logger.close()


@test.command()
@click.option("--no-interactive", is_flag=True, help="Run in non-interactive mode (no TUI)")
def integration(no_interactive):
    """Run Python integration tests against production cluster"""
    config = load_config()
    logger = TeeLogger("logs/guardian_test_integration.log")

    try:
        if no_interactive:
            display = SimpleDisplay(logger)
            run_integration_tests(display, config)
        else:
            display = launch_tui(logger, "guardian test integration")
            with display.live_display() as execute_work:
                execute_work(lambda d: run_integration_tests(d, config))
    finally:
        logger.close()
