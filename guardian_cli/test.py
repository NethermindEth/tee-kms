"""Test execution commands for Guardian CLI"""

import click
import os
from .config import get_config
from .connection_manager import get_connection_manager, TeeLogger
from .textual_display import launch_tui
from .vm import sync_current_state, sync_and_ensure_test_vm


@click.group()
def test():
    """Test execution"""
    pass


@test.command()
def unit():
    """Run Rust unit tests in TDX test VM"""
    # Ensure test VM is running and synced
    if not sync_and_ensure_test_vm():
        click.echo("❌ Failed to setup test VM. Cannot run unit tests.")
        return

    config_manager = get_config()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    # Setup logging
    log_file_path = os.path.join(os.getcwd(), "logs", "guardian_test_unit.log")
    logger = TeeLogger(log_file_path)

    display = launch_tui()

    def work_function(display):
        try:
            # Run unit tests in TDX test VM (sync already done in sync_and_ensure_test_vm)
            test_cmd = f"""
            cd {workspace}/test-vm-instance &&
            ssh -o StrictHostKeyChecking=no guardian@172.16.0.2 "cd /workspace && cargo test --workspace"
            """

            display.set_current_step("unit_tests", "Running Rust unit tests in TDX test VM")
            try:
                for line in conn_manager.execute_command_streaming(test_cmd, logger):
                    display.add_output(line)
                display.clear_current_step()
                display.add_output("✓ Unit tests completed successfully", important=True)
                display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
            except Exception as e:
                display.add_output(f"❌ Unit tests failed: {e}", important=True)
                display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                display.clear_current_step()
        finally:
            logger.close()

    with display.live_display() as execute_work:
        execute_work(work_function)


@test.command()
@click.option("--file", help="Specific chaos test file to run")
def chaos(file):
    """Run chaos tests against production cluster"""
    config_manager = get_config()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    # Setup logging
    log_file_path = os.path.join(os.getcwd(), "logs", "guardian_test_chaos.log")
    logger = TeeLogger(log_file_path)

    display = launch_tui()

    def work_function(display):
        try:
            # Sync code to remote
            display.set_current_step("sync", "Syncing code to remote host")
            if not sync_current_state(display):
                display.add_output("❌ Failed to sync code", important=True)
                display.clear_current_step()
                return
            display.add_output("✓ Code synced successfully", important=True)

            # Start production cluster and run chaos tests
            if file:
                cmd = f"""
                cd {workspace} &&
                echo "🚀 Starting production cluster..." &&
                ./scripts/setup-test-cluster.sh &&
                echo "🧪 Running chaos tests..." &&
                GUARDIAN_TEST_VM=node1 python3 -m pytest tests/{file} -v &&
                echo "🛑 Stopping production cluster..." &&
                ./scripts/stop-test-cluster.sh
                """
                step_desc = f"Running chaos tests for {file}"
            else:
                cmd = f"""
                cd {workspace} &&
                echo "🚀 Starting production cluster..." &&
                ./scripts/setup-test-cluster.sh &&
                echo "🧪 Running chaos tests..." &&
                GUARDIAN_TEST_VM=node1 python3 -m pytest tests/test_chaos.py -v &&
                echo "🛑 Stopping production cluster..." &&
                ./scripts/stop-test-cluster.sh
                """
                step_desc = "Running chaos tests"

            display.set_current_step("chaos_tests", step_desc)
            try:
                for line in conn_manager.execute_command_streaming(cmd, logger):
                    display.add_output(line)
                display.clear_current_step()
                display.add_output("✓ Chaos tests completed successfully", important=True)
                display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
            except Exception as e:
                display.add_output(f"❌ Chaos tests failed: {e}", important=True)
                display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                display.clear_current_step()
        finally:
            logger.close()

    with display.live_display() as execute_work:
        execute_work(work_function)


@test.command()
def integration():
    """Run Python integration tests against production cluster"""
    config_manager = get_config()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    # Setup logging
    log_file_path = os.path.join(os.getcwd(), "logs", "guardian_test_integration.log")
    logger = TeeLogger(log_file_path)

    display = launch_tui()

    def work_function(display):
        try:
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
                    display.add_output(line)
                display.clear_current_step()
                display.add_output("✓ Integration tests completed successfully", important=True)
                display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
            except Exception as e:
                display.add_output(f"❌ Integration tests failed: {e}", important=True)
                display.add_output(f"📝 Full log saved to: {log_file_path}", important=True)
                display.clear_current_step()
        finally:
            logger.close()

    with display.live_display() as execute_work:
        execute_work(work_function)
