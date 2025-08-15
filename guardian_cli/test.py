import click
from .utils import remote_execute, TeeLogger, load_config, sync_current_state
from .textual_display import launch_tui
from .vm import is_running, launch_tdx_vm


@click.group()
def test():
    """Test execution"""
    pass


@test.command()
def unit():
    """Run Rust unit tests in TDX test VM"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    logger = TeeLogger("logs/guardian_test_unit.log")

    try:
        display = launch_tui(logger, "guardian test unit")

        def work_function(display):
            # Simplified linear flow - no cleanup, just ensure readiness
            
            display.set_current_step("sync", "Syncing code to remote host")
            if not sync_current_state(display):
                display.add_output("❌ Failed to sync code")
                return False
            display.add_output("✓ Code synced successfully")

            # Idempotent operations - only do work if needed
            try:
                artifacts_changed = ensure_artifacts_built(display)
                
                # If artifacts changed, restart VM; otherwise just ensure it's running
                if artifacts_changed:
                    display.add_output("🔄 Restarting VM due to artifact changes...")
                    from .vm import stop_vm, is_running
                    if is_running():
                        stop_vm(display)
                    ensure_vm_running(display)
                else:
                    ensure_vm_running(display)
                    
                display.add_output("✅ TDX VM ready with Rust toolchain")
            except Exception as e:
                display.add_output(f"❌ Setup failed: {e}")
                return False

            display.set_current_step("unit_tests", "Running cargo test in TDX VM")
            test_cmd = f"""
            cd {workspace} &&
            echo "🧪 Running cargo test in QEMU TDX VM..." &&
            ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p 2222 root@localhost "
echo '🦀 Activating Rust toolchain...' &&
source /opt/rust/activate &&
echo '📁 Changing to workspace...' &&
cd /workspace &&
echo '🧪 Running cargo test...' &&
cargo test
            "
            """

            try:
                for line in remote_execute(config, test_cmd.strip(), streaming=True):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)
                display.clear_current_step()
                display.add_output("✅ Unit tests completed successfully")
                return True
            except Exception as e:
                display.add_output(f"❌ Unit tests failed: {e}")
                display.clear_current_step()
                return False

        result = None
        with display.live_display() as execute_work:
            result = execute_work(work_function)

        if not result:
            click.echo("❌ Failed to setup test VM. Cannot run unit tests.")

    finally:
        logger.close()


@test.command()
def integration():
    """Run Python integration tests against production cluster"""
    config = load_config()
    workspace = config["paths"]["workspace"]

    logger = TeeLogger("logs/guardian_test_integration.log")

    try:
        display = launch_tui(logger, "guardian test integration")

        def work_function(display):
            display.set_current_step("sync", "Syncing code to remote host")

            if not sync_current_state(display):
                display.add_output("❌ Failed to sync code")
                display.clear_current_step()
                return

            display.add_output("✓ Code synced successfully")

            cmd = f"""
            cd {workspace} &&
            echo "🧪 Running integration tests..." &&
            python3 -m pytest tests/ -v -k "not test_chaos"
            """

            display.set_current_step("integration_tests", "Running Python integration tests")
            try:
                for line in remote_execute(config, cmd.strip(), streaming=True):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)
                display.clear_current_step()
                display.add_output("✓ Integration tests completed successfully")
            except Exception as e:
                display.add_output(f"❌ Integration tests failed: {e}")
                display.clear_current_step()

        with display.live_display() as execute_work:
            execute_work(work_function)

    finally:
        logger.close()


# Helper functions for simplified test flow
def ensure_artifacts_built(display):
    """Build Nix artifacts with proper change detection"""
    from .utils import remote_execute, load_config
    
    config = load_config()
    workspace = config["paths"]["workspace"]
    
    display.set_current_step("artifacts", "Ensuring test artifacts are built")
    
    # 1. Hash the current test-vm dir (if exists)
    old_hash_cmd = f"cd {workspace} && test -L test-vm && find test-vm -type f -exec sha256sum {{}} \\; | sort | sha256sum | cut -d' ' -f1 || echo 'null'"
    old_hash_result = remote_execute(config, old_hash_cmd)
    old_hash = old_hash_result.stdout.strip()
    
    display.add_output(f"🔍 Current artifacts hash: {old_hash}")
    
    # 2. Always run nix-build (let Nix handle caching)
    display.add_output("🔨 Building test artifacts...")
    build_cmd = f"""cd {workspace} && 
        /nix/var/nix/profiles/default/bin/nix-build nix/test-vm.nix -o test-vm"""
    
    for line in remote_execute(config, build_cmd, streaming=True):
        if line:
            display.add_output(line)
    
    # 3. Hash the new test-vm dir
    new_hash_cmd = f"cd {workspace} && find test-vm -type f -exec sha256sum {{}} \\; | sort | sha256sum | cut -d' ' -f1"
    new_hash_result = remote_execute(config, new_hash_cmd)
    new_hash = new_hash_result.stdout.strip()
    
    display.add_output(f"🔍 New artifacts hash: {new_hash}")
    
    # 4. Check if artifacts changed
    if old_hash != new_hash:
        display.add_output("🔄 Artifacts changed - VM restart required")
        return True  # Indicates VM needs restart
    else:
        display.add_output("✅ Artifacts unchanged")
        return False  # No VM restart needed


def ensure_vm_running(display):
    """Start VM only if not running - idempotent"""
    from .utils import load_config
    from .vm import is_running, launch_tdx_vm
    
    config = load_config()
    workspace = config["paths"]["workspace"]
    
    display.set_current_step("vm_ready", "Ensuring TDX VM is running")
    
    if is_running(config):
        display.add_output("✅ VM is already running")
        return
    
    display.add_output("🚀 Starting TDX VM...")
    success, message = launch_tdx_vm(config, workspace)
    
    if not success:
        display.add_output(f"❌ VM launch failed: {message}")
        raise Exception(f"VM launch failed: {message}")
    
    display.add_output(f"✅ {message}")
    wait_for_ssh(display)


def wait_for_ssh(display):
    """Wait for SSH to be ready - single implementation"""
    from .utils import remote_execute, load_config
    
    config = load_config()
    
    display.set_current_step("ssh_ready", "Waiting for SSH to be ready")
    
    ssh_cmd = f"""
    for i in {{1..30}}; do
        if ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -p 2222 root@localhost "echo ready" 2>/dev/null | grep -q ready; then
            echo "✅ SSH ready"; break
        fi
        [ $i -eq 30 ] && echo "❌ SSH timeout" && exit 1
        echo "SSH wait ($i/30)"; sleep 5
    done
    """
    
    for line in remote_execute(config, ssh_cmd.strip(), streaming=True):
        if line:
            display.add_output(line)
