"""Test execution commands for Guardian CLI"""

import click
from .config import get_config
from .connection_manager import get_connection_manager
from .rich_display import create_rich_display
from .vm import sync_current_state, sync_and_ensure_test_vm


@click.group()
def test():
    """Test execution"""
    pass


@test.command()
def unit():
    """Run Rust unit tests in TDX test VM"""
    click.echo("🧪 Running unit tests in TDX test VM (firecracker)...")

    # Ensure test VM is running and synced
    if not sync_and_ensure_test_vm():
        return

    config_manager = get_config()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    # Run tests in TDX test VM with rich display
    test_cmd = f"""
    cd {workspace}/test-vm-instance &&
    ssh -o StrictHostKeyChecking=no guardian@172.16.0.2 "cd /workspace && cargo test --workspace"
    """

    display = create_rich_display()
    with display.live_display() as update:
        display.start_step("Running Rust unit tests in TDX test VM")
        try:
            for line in conn_manager.execute_command_streaming(test_cmd):
                display.add_output(line)
                update()
            display.complete_step(success=True)
        except Exception as e:
            display.add_output(f"❌ Unit tests failed: {e}", important=True)
            display.complete_step(success=False)


@test.command()
@click.option("--file", help="Specific test file to run")
def integration(file):
    """Run Python integration tests against production cluster"""
    click.echo("🧪 Running integration tests against production cluster...")

    config_manager = get_config()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    display = create_rich_display()
    with display.live_display() as update:
        # Sync code to remote
        display.start_step("Syncing code to remote host")
        if not sync_current_state():
            display.complete_step(success=False)
            return
        display.complete_step(success=True)

        # Start production cluster and run tests
        if file:
            cmd = f"""
            cd {workspace} &&
            echo "🚀 Starting production cluster..." &&
            ./scripts/setup-test-cluster.sh &&
            echo "🧪 Running integration tests..." &&
            GUARDIAN_TEST_VM=node1 python3 -m pytest tests/{file} -v &&
            echo "🛑 Stopping production cluster..." &&
            ./scripts/stop-test-cluster.sh
            """
            step_desc = f"Running integration tests for {file}"
        else:
            cmd = f"""
            cd {workspace} &&
            echo "🚀 Starting production cluster..." &&
            ./scripts/setup-test-cluster.sh &&
            echo "🧪 Running integration tests..." &&
            GUARDIAN_TEST_VM=node1 python3 -m pytest tests/ -v &&
            echo "🛑 Stopping production cluster..." &&
            ./scripts/stop-test-cluster.sh
            """
            step_desc = "Running all integration tests"

        display.start_step(step_desc)
        try:
            for line in conn_manager.execute_command_streaming(cmd):
                display.add_output(line)
                update()
            display.complete_step(success=True)
        except Exception as e:
            display.add_output(f"❌ Integration tests failed: {e}", important=True)
            display.complete_step(success=False)


@test.command()
@click.option("--file", help="Specific chaos test file to run")
def chaos(file):
    """Run chaos tests against production cluster"""
    click.echo("🧪 Running chaos tests against production cluster...")

    config_manager = get_config()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    display = create_rich_display()
    with display.live_display() as update:
        # Sync code to remote
        display.start_step("Syncing code to remote host")
        if not sync_current_state():
            display.complete_step(success=False)
            return
        display.complete_step(success=True)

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

        display.start_step(step_desc)
        try:
            for line in conn_manager.execute_command_streaming(cmd):
                display.add_output(line)
                update()
            display.complete_step(success=True)
        except Exception as e:
            display.add_output(f"❌ Chaos tests failed: {e}", important=True)
            display.complete_step(success=False)
