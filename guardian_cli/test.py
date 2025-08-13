import click
from .utils import remote_execute, TeeLogger, load_config, sync_current_state
from .textual_display import launch_tui
from .vm import is_running, cleanup_vm_resources, launch_tdx_vm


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

            # Smart VM management: restart only if Nix artifacts changed
            display.set_current_step("vm_build", "Building test VM")
            
            # Check existing artifacts
            old_result = remote_execute(config, f"cd {workspace} && [ -L test-vm ] && readlink test-vm || echo 'none'")
            old_artifacts = old_result.stdout.strip()
            
            # Always run nix-build with cleanup
            build_cmd = f"""cd {workspace} && (
                /nix/var/nix/profiles/default/bin/nix-build nix/test-vm.nix -o test-vm || true
            ) && (
                # Cleanup any readonly temp directories from build
                find . -name "*temp*" -type d -exec chmod -R +w {{}} \\; 2>/dev/null || true
                rm -rf *temp* 2>/dev/null || true
                # Ensure build succeeded
                [ -L test-vm ] || exit 1
            )"""
            try:
                for line in remote_execute(config, build_cmd, streaming=True):
                    if line is None:
                        display.send_heartbeat()
                    else:
                        display.add_output(line)
            except Exception as e:
                display.add_output(f"❌ VM build failed: {e}")
                return False
            
            # Check new artifacts and decide restart
            new_result = remote_execute(config, f"cd {workspace} && readlink test-vm")
            new_artifacts = new_result.stdout.strip()
            
            need_restart = (old_artifacts == "none" or old_artifacts != new_artifacts)
            
            if need_restart:
                if old_artifacts == "none":
                    display.add_output("🆕 No previous artifacts - launching new VM")
                else:
                    display.add_output("🔄 Artifacts changed - restarting VM")
                
                if is_running(config):
                    cleanup_vm_resources(display)
                
                display.set_current_step("vm_setup", "Setting up VM files")
                setup_cmd = f"cd {workspace} && mkdir -p test-vm-instance && cd test-vm-instance && rm -rf * && cp -rL ../test-vm/* ."
                for line in remote_execute(config, setup_cmd, streaming=True):
                    if line:
                        display.add_output(line)
                
                display.set_current_step("vm_start", "Launching TDX VM")
                success, message = launch_tdx_vm(config, workspace, mode="test")
                if not success:
                    display.add_output(f"❌ VM launch failed: {message}")
                    return False
                display.add_output(f"✅ {message}")
                
                display.set_current_step("vm_ssh", "Waiting for SSH ready")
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
            else:
                display.add_output("✅ Artifacts unchanged - checking VM status")
                
                # Check if VM is actually running
                if not is_running(config):
                    display.add_output("🔄 VM not running - need to start it")
                    
                    display.set_current_step("vm_setup", "Setting up VM files")
                    setup_cmd = f"cd {workspace} && mkdir -p test-vm-instance && cd test-vm-instance && rm -rf * && cp -rL ../test-vm/* ."
                    for line in remote_execute(config, setup_cmd, streaming=True):
                        if line:
                            display.add_output(line)
                    
                    display.set_current_step("vm_start", "Launching TDX VM")
                    success, message = launch_tdx_vm(config, workspace, mode="test")
                    if not success:
                        display.add_output(f"❌ VM launch failed: {message}")
                        return False
                    display.add_output(f"✅ {message}")
                    
                    display.set_current_step("vm_ssh", "Waiting for SSH ready")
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
                else:
                    display.add_output("✅ VM is running - using existing VM")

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
