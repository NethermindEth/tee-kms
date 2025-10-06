import click
from .utils import remote_execute, TeeLogger, load_config, sync_to_guest_vm, sync_nixos_tdx_to_remote
from .textual_display import launch_tui
from .vm import is_vm_running_and_ready, launch_tdx_vm, wait_for_vm_ready


@click.group()
def test():
    """Test execution"""
    pass


@test.command()
def unit():
    """Run Rust unit tests in TDX test VM"""
    config = load_config()
    logger = TeeLogger("logs/guardian_test_unit.log")

    try:
        display = launch_tui(logger, "guardian test unit")

        def work_function(display):
            display.set_current_step("vm_check", "Checking guest VM status")

            if not is_vm_running_and_ready(config):
                display.add_output("🚀 Guest VM not ready, launching...")
                try:
                    ensure_guest_vm_running(display, config)
                except Exception as e:
                    display.add_output(f"❌ Failed to launch guest VM: {e}")
                    raise e
            else:
                display.add_output("✅ Guest VM already running")

            display.set_current_step("sync", "Syncing code to guest VM")
            if not sync_to_guest_vm(display):
                display.add_output("❌ Failed to sync code")
                raise Exception("Failed to sync code")

            display.set_current_step("unit_tests", "Running cargo test in guest VM")
            test_cmd = "cd /workspace && cargo test"

            ssh_cmd = (
                f'ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p 2222 root@localhost "{test_cmd}"'
            )

            try:
                for line in remote_execute(config, ssh_cmd, streaming=True):
                    display.add_output(line)
                display.clear_current_step()
                display.add_output("✅ Unit tests completed")
            except Exception as e:
                display.add_output(f"❌ Unit tests failed: {e}")
                display.clear_current_step()
                raise e

        with display.live_display() as execute_work:
            execute_work(work_function)

    finally:
        logger.close()


@test.command()
def integration():
    """Run Python integration tests against production cluster"""
    config = load_config()

    logger = TeeLogger("logs/guardian_test_integration.log")

    try:
        display = launch_tui(logger, "guardian test integration")

        def work_function(display):
            display.set_current_step("sync", "Syncing code to guest VM")

            if not sync_to_guest_vm(display):
                display.add_output("❌ Failed to sync code")
                display.clear_current_step()
                return

            cmd = 'cd /workspace && python3 -m pytest tests/ -v -k "not test_chaos"'
            ssh_cmd = f'ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p 2222 root@localhost "{cmd}"'

            display.set_current_step("integration_tests", "Running integration tests")
            try:
                for line in remote_execute(config, ssh_cmd, streaming=True):
                    display.add_output(line)
                display.clear_current_step()
                display.add_output("✓ Integration tests completed")
            except Exception as e:
                display.add_output(f"❌ Integration tests failed: {e}")
                display.clear_current_step()

        with display.live_display() as execute_work:
            execute_work(work_function)

    finally:
        logger.close()


def ensure_guest_vm_running(display, config):
    """Ensure guest VM is running and ready"""
    
    display.set_current_step("sync-nixos", "Syncing nixos-tdx to remote host")
    sync_nixos_tdx_to_remote(display, config)
    
    display.set_current_step("build-vm", "Building guest VM image")
    display.add_output("🔨 Running nix build (this may take a while)...")
    
    build_cmd = "cd ~/nixos-tdx && nix build -f guest-vm.nix -L -o guest-vm-result 2>&1"
    
    build_failed = False
    for line in remote_execute(config, build_cmd, streaming=True):
        if line:
            if "error:" in line.lower():
                build_failed = True
                display.add_output(line)
            elif not line.startswith("copying path") and not line.startswith("Warning:"):
                display.add_output(f"[dim]{line}[/dim]")
    
    if build_failed:
        raise Exception("Nix build failed")
    
    verify_cmd = 'cd ~/nixos-tdx && ls -lh guest-vm-result/ 2>&1 | sed "s/^/[dim]/" | sed "s|$|[/dim]|"'
    display.add_output("[dim]Verifying build output:[/dim]")
    for line in remote_execute(config, verify_cmd, streaming=True):
        if line:
            display.add_output(line)
    
    display.add_output("✅ Guest VM image built")
    
    display.set_current_step("launch-vm", "Launching guest VM")
    success, msg = launch_tdx_vm(config)
    if not success:
        raise Exception(msg)
    display.add_output(f"✅ {msg}")
    
    display.set_current_step("wait-vm", "Waiting for guest VM SSH")
    wait_for_vm_ready(display, config, timeout=60)
    display.add_output("✅ Guest VM ready")
