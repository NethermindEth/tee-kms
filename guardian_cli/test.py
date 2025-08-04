import click
from .utils import remote_execute, TeeLogger, load_config, sync_current_state
from .textual_display import launch_tui
from .vm import is_running, cleanup_vm_resources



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



            display.set_current_step("sync", "Syncing code to remote host")
            if not sync_current_state(display):
                display.add_output("❌ Failed to sync code")
                return False
            display.add_output("✓ Code synced successfully")



            # Ensure test VM is ready
            display.set_current_step("vm_check", "Checking if test VM is running")
            config = load_config()
            
            if is_running(config):
                display.add_output("✅ VM already running")
            else:
                display.add_output("🚀 Starting test VM...")
                
                # Step 1: Build VM if needed (only command that might need heartbeat)
                display.set_current_step("vm_build", "Building test VM (if needed)")
                build_cmd = f"cd {workspace} && (test -L test-vm || nix-build nix/test-vm.nix -o test-vm)"
                try:
                    for line in remote_execute(config, build_cmd, streaming=True):
                        if line is None:
                            display.send_heartbeat()  # Only for Nix build
                        else:
                            display.add_output(line)
                except Exception as e:
                    display.add_output(f"❌ VM build failed: {e}")
                    return False
                
                # Step 2: Setup (fast, no heartbeat needed)
                display.set_current_step("vm_setup", "Setting up VM files")
                setup_cmd = f"""
                cd {workspace} && pkill -f qemu-system-x86_64 2>/dev/null || true && sleep 1 &&
                mkdir -p test-vm-instance && cd test-vm-instance && cp -L ../test-vm/* . 2>/dev/null || true
                """
                for line in remote_execute(config, setup_cmd.strip(), streaming=True):
                    if line: display.add_output(line)
                
                # Step 3: Start QEMU (fast, no heartbeat needed)  
                display.set_current_step("vm_start", "Starting QEMU TDX VM")
                qemu_cmd = f"""
                cd {workspace}/test-vm-instance &&
                qemu-system-x86_64 -machine q35,confidential-guest-support=tdx0 -object tdx-guest,id=tdx0 \\
                -cpu host -enable-kvm -m 4G -kernel vmlinux -initrd rootfs.img \\
                -netdev user,id=net0,hostfwd=tcp::2222-:22 -device virtio-net-pci,netdev=net0 \\
                -nographic -daemonize
                """
                for line in remote_execute(config, qemu_cmd.strip(), streaming=True):
                    if line: display.add_output(line)
                
                # Step 4: Wait for SSH (fast, no heartbeat needed)
                display.set_current_step("vm_ssh", "Waiting for SSH ready")
                ssh_cmd = f"""
                for i in {{1..10}}; do
                    if ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -p 2222 root@localhost "echo ready" 2>/dev/null; then
                        echo "✅ SSH ready"; break
                    fi
                    [ $i -eq 10 ] && echo "❌ SSH timeout" && exit 1
                    echo "Waiting... ($i/10)"; sleep 1
                done
                """
                for line in remote_execute(config, ssh_cmd.strip(), streaming=True):
                    if line: display.add_output(line)

            display.add_output("✅ TDX VM ready with Rust toolchain")

            display.set_current_step("unit_tests", "Running cargo test in TDX VM")
            test_cmd = f"""
            cd {workspace}/test-vm-instance &&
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



