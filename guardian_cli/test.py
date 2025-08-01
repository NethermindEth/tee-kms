import click
from .utils import remote_execute, TeeLogger, load_config, sync_current_state
from .textual_display import launch_tui
from .vm import ensure_test_vm, cleanup_vm_resources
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
                display.add_output("⚠️ Cleanup had issues, continuing...")
            else:
                display.add_output("✅ Previous instances cleaned up")

            display.set_current_step("network", "Setting up fresh network configuration")
            display.add_output("🌐 Setting up networking...")
            if not setup_host_networking():
                display.add_output("❌ Network setup failed")
                return False
            display.add_output("✅ Network configured")

            display.set_current_step("sync", "Syncing code to remote host")
            if not sync_current_state(display):
                display.add_output("❌ Failed to sync code")
                return False
            display.add_output("✓ Code synced successfully")

            # Compile tests on host (no-run)
            display.set_current_step("compile", "Compiling tests on host")
            compile_cmd = f"""
            cd {workspace} &&
            export PATH="$HOME/.cargo/bin:$PATH" &&
            echo "🔨 Compiling tests on host..." &&
            cargo build --tests --bins &&
            mkdir -p test-vm-instance/test-binaries &&
            rm -rf test-vm-instance/test-binaries/* &&
            find target/debug/deps -name "*-*" -type f -executable | grep -E "(test|spec)" | while read binary; do
                echo "Found test binary: $(basename $binary)"
                cp "$binary" test-vm-instance/test-binaries/
            done &&
            find target/debug -name "*test*" -type f -executable | while read binary; do
                echo "Found test binary: $(basename $binary)"
                cp "$binary" test-vm-instance/test-binaries/
            done &&
            echo "✅ Test binaries collected: $(ls test-vm-instance/test-binaries/ | wc -l) files"
            """

            try:
                for line in remote_execute(config, compile_cmd.strip(), streaming=True):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)
                display.add_output("✅ Tests compiled on host")
            except Exception as e:
                display.add_output(f"❌ Test compilation failed: {e}")
                display.clear_current_step()
                return False

            # Create test binaries image
            if not create_test_binaries_volume(workspace, display):
                display.add_output("❌ Failed to create test binaries volume")
                return False

            if not ensure_test_vm(display):
                display.add_output("❌ Failed to setup test VM")
                return False

            display.add_output("✅ Test binaries available in VM")

            display.set_current_step("unit_tests", "Running pre-compiled tests in TDX VM")
            test_cmd = f"""
            cd {workspace}/test-vm-instance &&
            echo "🧪 Running pre-compiled tests in QEMU TDX VM..." &&
            ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -p 2222 root@localhost "
echo '🔧 Mounting test binaries...' &&
mkdir -p /tests &&
mount /dev/vdc /tests &&
echo '📁 Test binaries mounted at /tests' &&
ls -la /tests/ &&
echo '🧪 Running test binaries...' &&
/opt/runtime/bin/run-tests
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
                display.add_output("✓ Integration tests completed successfully")
            except Exception as e:
                display.add_output(f"❌ Integration tests failed: {e}")
                display.clear_current_step()

        with display.live_display() as execute_work:
            execute_work(work_function)

    finally:
        logger.close()


def create_test_binaries_volume(workspace, display):
    """Create test-binaries.ext4 using mke2fs directly from test binaries"""
    config = load_config()
    display.set_current_step("test-binaries-image", "Creating test binaries image")

    cmd = f"""
    cd {workspace} &&
    mkdir -p test-vm-instance/test-binaries-mount &&
    cp -r test-vm-instance/test-binaries/* test-vm-instance/test-binaries-mount/ 2>/dev/null || echo "No test binaries to copy" &&
    
    # Calculate dynamic size based on actual content
    if [ -d test-vm-instance/test-binaries-mount ] && [ "$(ls -A test-vm-instance/test-binaries-mount)" ]; then
        echo "📏 Calculating required filesystem size..."
        TOTAL_BYTES=$(du -sb test-vm-instance/test-binaries-mount/ | cut -f1)
        echo "Content size: $(numfmt --to=iec $TOTAL_BYTES)"
        
        # Add 100% padding for filesystem overhead, metadata, and safety margin
        PADDED_BYTES=$((TOTAL_BYTES * 2))
        
        # Convert to MB and ensure minimum of 10MB
        SIZE_MB=$((PADDED_BYTES / 1024 / 1024 + 1))
        if [ $SIZE_MB -lt 10 ]; then
            SIZE_MB=10
        fi
        
        echo "Filesystem size: ${{SIZE_MB}}MB ($(numfmt --to=iec $((SIZE_MB * 1024 * 1024))))"
    else
        echo "No test binaries found, using minimum size"
        SIZE_MB=10
    fi &&
    
    rm -f test-vm-instance/test-binaries.ext4 &&
    echo "🔨 Creating ext4 filesystem with ${{SIZE_MB}}MB..." &&
    mke2fs -d test-vm-instance/test-binaries-mount/ -t ext4 test-vm-instance/test-binaries.ext4 ${{SIZE_MB}}M
    """

    try:
        for line in remote_execute(config, cmd.strip(), streaming=True):
            if line is None:
                display.send_heartbeat()
            else:
                display.add_output(line)
        display.add_output("✅ Test binaries image created at test-vm-instance/test-binaries.ext4")
        display.clear_current_step()
        return True
    except Exception as e:
        display.add_output(f"❌ Failed to create test binaries image: {e}")
        display.clear_current_step()
        return False
