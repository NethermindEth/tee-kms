"""Test execution commands for Guardian CLI"""

import click
import os
from .config import get_config
from .connection_manager import get_connection_manager, TeeLogger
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
    # Setup logging FIRST - before any potential failures
    log_file_path = os.path.join(os.getcwd(), "logs", "guardian_test_unit.log")
    logger = TeeLogger(log_file_path)

    try:
        logger.write("Starting guardian test unit command")

        config_manager = get_config()
        if not config_manager.exists():
            logger.write("❌ Not configured. Run 'guardian setup' first.")
            click.echo("❌ Not configured. Run 'guardian setup' first.")
            return

        conn_manager = get_connection_manager(config_manager.get())
        workspace = config_manager.get_paths_config()["workspace"]

        display = launch_tui(logger, "guardian test unit")

        def work_function(display):
            # 1. Clean up previous instances using reusable VM cleanup function
            display.set_current_step("cleanup", "Cleaning up previous VM instances")
            if not cleanup_vm_resources(display):
                display.add_output("⚠️ Cleanup had issues, continuing...", important=True)
            else:
                display.add_output("✅ Previous instances cleaned up", important=True)

            # 2. Setup fresh network using existing network setup function
            display.set_current_step("network", "Setting up fresh network configuration")
            display.add_output("🌐 Setting up networking...")
            if not setup_host_networking():
                display.add_output("❌ Network setup failed", important=True)
                return False
            display.add_output("✅ Network configured", important=True)

            # 3. Sync code to remote host
            display.set_current_step("sync", "Syncing code to remote host")
            if not sync_current_state(display):
                display.add_output("❌ Failed to sync code", important=True)
                return False
            display.add_output("✓ Code synced successfully", important=True)

            # 4. Ensure test VM is running
            if not ensure_test_vm(display):
                display.add_output("❌ Failed to setup test VM", important=True)
                return False

            # 5. Sync code to VM
            if not sync_code_to_vm(display):
                display.add_output("❌ Failed to sync code to VM", important=True)
                return False

            # 6. Run Rust unit tests in TDX VM
            display.set_current_step("unit_tests", "Running Rust unit tests in TDX VM")
            test_cmd = f"""
            cd {workspace}/test-vm-instance &&
            echo "🦀 Running Rust unit tests in TDX VM..." &&
            ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null guardian@172.16.0.2 "
                cd /workspace &&
                echo '🔨 Building tests...' &&
                cargo build --tests &&
                echo '🧪 Running unit tests...' &&
                cargo test --lib --bins
            "
            """

            try:
                for line in conn_manager.execute_command_streaming(test_cmd):
                    if line is None:  # Heartbeat signal
                        display.send_heartbeat()
                    else:
                        display.add_output(line)
                display.add_output("✅ Unit tests completed successfully", important=True)
                display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                return True
            except Exception as e:
                display.add_output(f"❌ Unit tests failed: {e}", important=True)
                display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                return False

        # Execute the work using the concurrent pattern
        result = None
        with display.live_display() as execute_work:
            result = execute_work(work_function)

        if not result:
            logger.write("❌ Failed to setup test VM. Cannot run unit tests.")
            click.echo("❌ Failed to setup test VM. Cannot run unit tests.")

    finally:
        logger.close()


@test.command()
def integration():
    """Run Python integration tests against production cluster"""
    # Setup logging FIRST - before any potential failures
    log_file_path = os.path.join(os.getcwd(), "logs", "guardian_test_integration.log")
    logger = TeeLogger(log_file_path)

    try:
        logger.write("Starting guardian test integration command")

        config_manager = get_config()
        conn_manager = get_connection_manager(config_manager.get())
        workspace = config_manager.get_paths_config()["workspace"]

        display = launch_tui(command_name="guardian test chaos")

        def work_function(display):
            # Sync code to remote
            display.set_current_step("sync", "Syncing code to remote host")

            if not sync_current_state(display):
                display.add_output("❌ Failed to sync code", important=True)
                display.clear_current_step()
                return

            display.add_output("✓ Code synced successfully", important=True)

            # Start production cluster and run integration tests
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
                for line in conn_manager.execute_command_streaming(cmd, logger):
                    if line is None:  # Heartbeat signal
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
