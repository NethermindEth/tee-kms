import click
import os
from .utils import load_config
from .utils import remote_execute, TeeLogger
from .textual_display import launch_tui
from .vm import sync_current_state, ensure_test_vm, sync_code_to_vm, cleanup_vm_resources
from .network import setup_host_networking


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
            display.set_current_step("cleanup", "Cleaning up previous VM instances")
            if not cleanup_vm_resources(display):
                display.add_output("⚠️ Cleanup had issues, continuing...", important=True)
            else:
                display.add_output("✅ Previous instances cleaned up", important=True)

            display.set_current_step("network", "Setting up fresh network configuration")
            display.add_output("🌐 Setting up networking...")
            if not setup_host_networking():
                display.add_output("❌ Network setup failed", important=True)
                return False
            display.add_output("✅ Network configured", important=True)

            display.set_current_step("sync", "Syncing code to remote host")
            if not sync_current_state(display):
                display.add_output("❌ Failed to sync code", important=True)
                return False
            display.add_output("✓ Code synced successfully", important=True)

            if not ensure_test_vm(display):
                display.add_output("❌ Failed to setup test VM", important=True)
                return False

            display.add_output("✅ Code available at /workspace in VM", important=True)

            display.set_current_step("unit_tests", "Running Rust unit tests in TDX VM")
            test_cmd = f"""
            cd {workspace}/test-vm-instance &&
            echo "🦀 Running Rust unit tests in TDX VM..." &&
            ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@172.16.0.2 "
                export PATH='/opt/rust/bin:/bin:/sbin:/usr/bin:/usr/sbin' &&
                export LD_LIBRARY_PATH='/opt/rust/lib:/opt/rust/lib64' &&
                export CARGO_HOME='/tmp/cargo-home' &&
                export RUSTUP_HOME='/tmp/rustup-home' &&
                export CARGO_TARGET_DIR='/tmp/target' &&
                cd /workspace &&
                echo '🔧 Verifying Rust toolchain...' &&
                rustc --version &&
                cargo --version &&
                echo '🔨 Building tests...' &&
                cargo build --tests &&
                echo '🧪 Running unit tests...' &&
                cargo test --lib --bins
            "
            """

            try:
                for line in remote_execute(config, test_cmd.strip(), streaming=True):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)
                display.clear_current_step()
                display.add_output("✅ Unit tests completed successfully", important=True)
                return True
            except Exception as e:
                display.add_output(f"❌ Unit tests failed: {e}", important=True)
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
                display.add_output("❌ Failed to sync code", important=True)
                display.clear_current_step()
                return

            display.add_output("✓ Code synced successfully", important=True)

            cmd = f"""
            cd {workspace} &&
            echo "🚀 Starting production cluster..." &&
            ./scripts/setup-test-cluster.sh &&
            echo "🧪 Running integration tests..." &&
            GUARDIAN_TEST_VM=node1 python3 -m pytest tests/ -v -k "not test_chaos" &&
            echo "🛑 Stopping production cluster..." &&
            ./scripts/stop-test-cluster.sh
            """

            display.set_current_step("integration_tests", "Running Python integration tests")
            try:
                for line in remote_execute(config, cmd.strip(), streaming=True):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)
                display.clear_current_step()
                display.add_output("✓ Integration tests completed successfully", important=True)
                display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
            except Exception as e:
                display.add_output(f"❌ Integration tests failed: {e}", important=True)
                display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                display.clear_current_step()

        with display.live_display() as execute_work:
            execute_work(work_function)

    finally:
        logger.close()
