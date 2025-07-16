"""VM management commands for Guardian CLI"""

import click
import subprocess
import tempfile
import os
import time
from .config import get_config
from .connection_manager import get_connection_manager
from .textual_display import launch_tui
from .network import verify_network_ready, setup_host_networking

# Test VM constants
TEST_VM_NAME = "test-vm"
TEST_VM_IP = "192.168.100.50"


@click.group()
def vm():
    """VM management and observability"""
    pass


@vm.command()
def list():
    """List all running Firecracker VMs (optimized)"""
    click.echo("🔍 Guardian VMs")

    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config_manager.get_paths_config()["workspace"]

    # Optimized VM status check - much faster than original
    check_cmd = f"""
    cd {workspace} 2>/dev/null || {{ echo "❌ Workspace not found"; exit 1; }}
    
    # Quick VM instance check
    if [ -d test-vm-instance ] && [ -f test-vm-instance/vm.pid ]; then
        PID=$(cat test-vm-instance/vm.pid 2>/dev/null)
        if [ -n "$PID" ] && kill -0 $PID 2>/dev/null; then
            UPTIME=$(ps -o etime= -p $PID 2>/dev/null | tr -d ' ')
            echo "test-vm-instance    🟢 Running    PID:$PID    Up:$UPTIME"
        else
            echo "test-vm-instance    🔴 Dead      PID:$PID (stale)"
        fi
    elif [ -d test-vm-instance ]; then
        echo "test-vm-instance    ⚫ Stopped    No PID file"
    else
        echo "No VM instances found"
    fi
    
    # Quick firecracker process check
    echo ""
    echo "Active Firecracker processes:"
    pgrep -f firecracker | head -5 | while read pid; do
        cmd=$(ps -p $pid -o args --no-headers 2>/dev/null | cut -c1-60)
        echo "  PID $pid: $cmd"
    done 2>/dev/null || echo "  No active Firecracker processes"
    """

    try:
        stdout, stderr = conn_manager.execute_command(check_cmd)
        click.echo(stdout)
        if stderr and "pgrep" not in stderr and "ps" not in stderr:
            click.echo(f"⚠️  {stderr}")
    except Exception as e:
        click.echo(f"❌ Failed to check VM status: {e}")
        return


def _run_subprocess_streaming(cmd, display=None):
    """Run subprocess with streaming output to display"""
    import subprocess

    process = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, universal_newlines=True
    )

    output_lines = []
    for line in iter(process.stdout.readline, ""):
        line = line.rstrip()
        if line:
            output_lines.append(line)
            if display:
                display.add_output(line)

    process.wait()
    return process.returncode, "\n".join(output_lines)


def sync_current_state(display=None):
    """Sync current git state to remote host"""
    import subprocess
    import tempfile
    import os

    config_manager = get_config()
    config = config_manager.get()
    remote = config["remote"]
    workspace = config["paths"]["workspace"]
    conn_manager = get_connection_manager(config)

    try:
        if subprocess.run(["git", "rev-parse", "--git-dir"], capture_output=True).returncode != 0:
            if display:
                display.add_output("❌ Not in a git repository", important=True)
            else:
                click.echo("❌ Not in a git repository")
            return False

        if display:
            display.add_output("🔍 Finding merge base with origin...")

        merge_base = subprocess.run(["git", "merge-base", "HEAD", "origin/main"], capture_output=True, text=True)
        if merge_base.returncode != 0:
            merge_base = subprocess.run(["git", "merge-base", "HEAD", "origin/master"], capture_output=True, text=True)
        base = merge_base.stdout.strip() if merge_base.returncode == 0 else "HEAD"

        # Validate that the base commit exists in current branch (fixes squashed commit issues)
        if base != "HEAD":
            validate_result = subprocess.run(["git", "cat-file", "-e", base], capture_output=True)
            if validate_result.returncode != 0:
                error_msg = "❌ Cannot sync: Your local branch history conflicts with origin."
                detail_msg = "💡 This often happens after squashing commits."
                fix_msg = "🔧 Please push your changes to origin first:"
                current_branch = subprocess.run(
                    ["git", "branch", "--show-current"], capture_output=True, text=True
                ).stdout.strip()
                cmd_msg = f"   git push origin {current_branch} --force-with-lease"

                if display:
                    display.add_output(error_msg, important=True)
                    display.add_output(detail_msg)
                    display.add_output(fix_msg)
                    display.add_output(cmd_msg)
                else:
                    click.echo(error_msg)
                    click.echo(detail_msg)
                    click.echo(fix_msg)
                    click.echo(cmd_msg)
                return False

        if display:
            display.add_output("📊 Checking for local changes...")

        has_changes = bool(
            subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
        )
        local_head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()

        if base == local_head and not has_changes:
            if display:
                display.add_output("✅ Already up to date, no sync needed")
            return True

        with tempfile.TemporaryDirectory() as temp_dir:
            bundle_path = os.path.join(temp_dir, "sync.bundle")

            if has_changes:
                if display:
                    display.add_output("📦 Staging local changes...")
                returncode, output = _run_subprocess_streaming(["git", "add", "."], display)
                if returncode != 0:
                    return False

                if display:
                    display.add_output("💾 Creating temporary commit...")
                returncode, output = _run_subprocess_streaming(["git", "commit", "-m", "temp sync"], display)
                if returncode != 0:
                    return False

            if display:
                display.add_output("📦 Creating git bundle...")

            bundle_range = f"{base}..HEAD" if base != "HEAD" else "HEAD"
            result = subprocess.run(
                ["git", "bundle", "create", bundle_path, bundle_range], capture_output=True, text=True
            )

            if has_changes:
                if display:
                    display.add_output("🔄 Resetting temporary commit...")
                returncode, output = _run_subprocess_streaming(["git", "reset", "HEAD~1"], display)

            if result.returncode != 0:
                error_msg = f"❌ Bundle creation failed: {result.stderr}"
                if display:
                    display.add_output(error_msg, important=True)
                else:
                    click.echo(error_msg)

                if "bad revision" in result.stderr.lower() or "unknown revision" in result.stderr.lower():
                    detail_msg = "💡 Branch history conflicts with origin. Push your changes first:"
                    current_branch = subprocess.run(
                        ["git", "branch", "--show-current"], capture_output=True, text=True
                    ).stdout.strip()
                    cmd_msg = f"   git push origin {current_branch} --force-with-lease"

                    if display:
                        display.add_output(detail_msg)
                        display.add_output(cmd_msg)
                    else:
                        click.echo(detail_msg)
                        click.echo(cmd_msg)
                return False

            if display:
                display.add_output("📤 Transferring bundle to remote host...")

            scp_result = subprocess.run(
                [
                    "scp",
                    "-i",
                    remote["ssh_key"],
                    bundle_path,
                    f"{remote['username']}@{remote['host']}:/tmp/sync.bundle",
                ],
                capture_output=True,
            )

            if scp_result.returncode != 0:
                error_msg = "❌ Transfer failed"
                if display:
                    display.add_output(error_msg, important=True)
                else:
                    click.echo(error_msg)
                return False

            if display:
                display.add_output("🏗️ Initializing remote workspace...")

            init_cmd = f"mkdir -p {workspace} && cd {workspace} && (git status >/dev/null 2>&1 || (git init && git config user.email guardian@localhost && git config user.name Guardian))"
            conn_manager.execute_command(init_cmd)

            if display:
                display.add_output("🔄 Force resetting remote repository to clean state...")

            # Force reset remote repository to clean state
            reset_cmd = f"""cd {workspace} && 
                git fetch origin --force 2>/dev/null || true &&
                git reset --hard origin/main 2>/dev/null || git reset --hard origin/master 2>/dev/null || true &&
                git clean -fd &&
                git checkout -f {base} 2>/dev/null || git checkout -f origin/main 2>/dev/null || git checkout -f origin/master 2>/dev/null || true"""

            stdout, stderr = conn_manager.execute_command(reset_cmd)
            if display and stdout:
                display.add_output(f"Reset output: {stdout}")

            if display:
                display.add_output("🔀 Applying local changes with force reset...")

            # Apply bundle with force reset instead of merge to avoid conflicts
            apply_cmd = f"""cd {workspace} && 
                git fetch /tmp/sync.bundle &&
                git reset --hard FETCH_HEAD &&
                rm /tmp/sync.bundle"""
            stdout, stderr = conn_manager.execute_command(apply_cmd)

            if stderr and "error" in stderr.lower():
                error_msg = f"❌ Apply failed: {stderr}"
                if display:
                    display.add_output(error_msg, important=True)
                else:
                    click.echo(error_msg)
                return False

            if display:
                display.add_output("✅ Sync completed successfully")

            return True

    except subprocess.CalledProcessError as e:
        error_msg = f"❌ Git operation failed: {e}"
        if display:
            display.add_output(error_msg, important=True)
        else:
            click.echo(error_msg)
        return False
    except Exception as e:
        error_msg = f"❌ Sync failed: {e}"
        if display:
            display.add_output(error_msg, important=True)
        else:
            click.echo(error_msg)
        return False


def sync_and_ensure_test_vm():
    """Sync code and ensure test VM is running with simplified Nix-only approach"""
    config_manager = get_config()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    display = launch_tui()

    def work_function(display):
        """Work function that runs in worker thread"""
        # Sync current state to remote
        display.set_current_step("sync", "Syncing code to remote host")
        if not sync_current_state(display):
            display.add_output("❌ Failed to sync code", important=True)
            display.clear_current_step()
            return False
        display.add_output("✓ Code synced successfully", important=True)

        # Let nix handle rebuilds (nix caching makes this fast)
        build_cmd = f"""
            cd {workspace} &&
            
            echo "🔨 Building TDX test VM..."
            /nix/var/nix/profiles/default/bin/nix-build nix/test-vm.nix -o test-vm &&
            echo "✅ VM built: $(readlink test-vm)"
            """

        display.set_current_step("build", "Building TDX test VM")
        try:
            for line in conn_manager.execute_command_streaming(build_cmd):
                display.add_output(line)
            display.add_output("✅ VM built successfully", important=True)
        except Exception as e:
            display.add_output(f"❌ Failed to build test VM: {e}", important=True)
            display.clear_current_step()
            return False

        # Verify network is ready after VM is built
        display.set_current_step("network", "Verifying network configuration")
        if not verify_network_ready():
            display.add_output("❌ Network not ready. Setting up networking...", important=True)
            if not setup_host_networking():
                display.add_output("❌ Network setup failed", important=True)
                display.clear_current_step()
                return False
        display.add_output("✅ Network configuration verified", important=True)

        # Set up and start TDX test VM
        setup_cmd = f"""
            cd {workspace} &&
            echo "📁 Using VM files from: $(readlink test-vm)"
            mkdir -p test-vm-instance &&
            cd test-vm-instance &&
            
            # Copy files from nix result
            echo "📁 Setting up VM files..."
            rm -f vmlinux rootfs.img launch-firecracker-vm.sh 2>/dev/null || true &&
            
            if [ -f ../test-vm/vmlinux ]; then
                cp -L ../test-vm/vmlinux . && echo "✅ Copied vmlinux"
            else
                echo "❌ vmlinux not found in ../test-vm/"
                exit 1
            fi &&
            
            if [ -f ../test-vm/rootfs.img ]; then
                cp -L ../test-vm/rootfs.img . && echo "✅ Copied rootfs.img"
            else
                echo "❌ rootfs.img not found in ../test-vm/"
                exit 1
            fi &&
            
            if [ -f ../test-vm/launch-firecracker-vm.sh ]; then
                cp -L ../test-vm/launch-firecracker-vm.sh . && echo "✅ Copied launch script"
            else
                echo "❌ launch-firecracker-vm.sh not found in ../test-vm/"
                exit 1
            fi &&
            
            # Set permissions
            chmod 644 vmlinux rootfs.img &&
            chmod +x launch-firecracker-vm.sh &&
            
            # Kill existing VM if running
            if [ -f vm.pid ] && kill -0 $(cat vm.pid) 2>/dev/null; then
                echo "🔄 Stopping existing VM..."
                kill $(cat vm.pid) || true
                sleep 2
                rm -f vm.pid
            fi &&
            
            # Start Firecracker VM
            echo "🔥 Starting Firecracker VM..."
            ./launch-firecracker-vm.sh > vm.log 2>&1 &
            SHELL_PID=$!
            
            # Wait for actual Firecracker process to start
            sleep 2
            FIRECRACKER_PID=$(pgrep -f "firecracker.*api-sock" | head -1)
            if [ -n "$FIRECRACKER_PID" ]; then
                echo $FIRECRACKER_PID > vm.pid
                echo "✅ Firecracker started (PID: $FIRECRACKER_PID)"
            else
                echo "❌ Firecracker process not found"
                exit 1
            fi &&
            
            # Wait for SSH to be ready (direct connection to guest IP)
            echo "⏳ Waiting for VM to boot and SSH to be ready..."
            for i in {{1..30}}; do
                if ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null guardian@172.16.0.2 "echo 'ready'" 2>/dev/null; then
                    echo "✅ VM ready (attempt $i)"
                    break
                fi
                if [ $i -eq 30 ]; then
                    echo "❌ VM failed to start after 2.5 minutes"
                    echo "VM log:"
                    tail -20 vm.log
                    exit 1
                fi
                if [ $((i % 5)) -eq 0 ]; then
                    echo "Attempt $i/30: Still waiting..."
                fi
                sleep 5
            done
            """

        display.set_current_step("setup", "Setting up and starting TDX test VM")
        try:
            for line in conn_manager.execute_command_streaming(setup_cmd):
                display.add_output(line)
            display.add_output("✅ TDX test VM started successfully", important=True)
        except Exception as e:
            display.add_output(f"❌ Failed to setup test VM: {e}", important=True)
            display.clear_current_step()
            return False

        # Sync workspace to TDX test VM
        sync_cmd = f"""
            cd {workspace}/test-vm-instance &&
            rsync -avz --delete \
                --exclude target/ \
                --exclude .git/ \
                --exclude test-vm/ \
                --exclude test-vm-instance/ \
                -e "ssh -o StrictHostKeyChecking=no" \
                {workspace}/ guardian@172.16.0.2:/workspace/
            """

        display.set_current_step("sync_vm", "Syncing code to test VM")
        try:
            stdout, stderr = conn_manager.execute_command(sync_cmd)
            if stderr and "error" in stderr.lower():
                display.add_output(f"❌ Failed to sync to test VM: {stderr}", important=True)
                display.clear_current_step()
                return False
            display.add_output("✅ Code synced to test VM", important=True)
            display.clear_current_step()
            return True
        except Exception as e:
            display.add_output(f"❌ Test VM sync failed: {e}", important=True)
            display.clear_current_step()
            return False

    # Execute the work using the new concurrent pattern
    with display.live_display() as execute_work:
        execute_work(work_function)
        return True
        display.add_output("✅ Network configuration verified", important=True)
        update()

        # Set up and start TDX test VM
        setup_cmd = f"""
            cd {workspace} &&
            echo "📁 Using VM files from: $(readlink test-vm)"
            mkdir -p test-vm-instance &&
            cd test-vm-instance &&
            
            # Copy files from nix result
            echo "📁 Setting up VM files..."
            rm -f vmlinux rootfs.img launch-firecracker-vm.sh 2>/dev/null || true &&
            
            if [ -f ../test-vm/vmlinux ]; then
                cp -L ../test-vm/vmlinux . && echo "✅ Copied vmlinux"
            else
                echo "❌ vmlinux not found in ../test-vm/"
                exit 1
            fi &&
            
            if [ -f ../test-vm/rootfs.img ]; then
                cp -L ../test-vm/rootfs.img . && echo "✅ Copied rootfs.img"
            else
                echo "❌ rootfs.img not found in ../test-vm/"
                exit 1
            fi &&
            
            if [ -f ../test-vm/launch-firecracker-vm.sh ]; then
                cp -L ../test-vm/launch-firecracker-vm.sh . && echo "✅ Copied launch script"
            else
                echo "❌ launch-firecracker-vm.sh not found in ../test-vm/"
                exit 1
            fi &&
            
            # Set permissions
            chmod 644 vmlinux rootfs.img &&
            chmod +x launch-firecracker-vm.sh &&
            
            # Kill existing VM if running
            if [ -f vm.pid ] && kill -0 $(cat vm.pid) 2>/dev/null; then
                echo "🔄 Stopping existing VM..."
                kill $(cat vm.pid) || true
                sleep 2
                rm -f vm.pid
            fi &&
            
            # Start Firecracker VM
            echo "🔥 Starting Firecracker VM..."
            ./launch-firecracker-vm.sh > vm.log 2>&1 &
            SHELL_PID=$!
            
            # Wait for actual Firecracker process to start
            sleep 2
            FIRECRACKER_PID=$(pgrep -f "firecracker.*api-sock" | head -1)
            if [ -n "$FIRECRACKER_PID" ]; then
                echo $FIRECRACKER_PID > vm.pid
                echo "✅ Firecracker started (PID: $FIRECRACKER_PID)"
            else
                echo "❌ Firecracker process not found"
                exit 1
            fi &&
            
            # Wait for SSH to be ready (direct connection to guest IP)
            echo "⏳ Waiting for VM to boot and SSH to be ready..."
            for i in {{1..30}}; do
                if ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null guardian@172.16.0.2 "echo 'ready'" 2>/dev/null; then
                    echo "✅ VM ready (attempt $i)"
                    break
                fi
                if [ $i -eq 30 ]; then
                    echo "❌ VM failed to start after 2.5 minutes"
                    echo "VM log:"
                    tail -20 vm.log
                    exit 1
                fi
                if [ $((i % 5)) -eq 0 ]; then
                    echo "Attempt $i/30: Still waiting..."
                fi
                sleep 5
            done
            """

        display.set_current_step("setup", "Setting up and starting TDX test VM")
        try:
            for line in conn_manager.execute_command_streaming(setup_cmd):
                display.add_output(line)
                update()
            display.add_output("✅ TDX test VM started successfully", important=True)
            update()
        except Exception as e:
            display.add_output(f"❌ Failed to setup test VM: {e}", important=True)
            display.clear_current_step()
            update()
            return False

        # Sync workspace to TDX test VM
        sync_cmd = f"""
            cd {workspace}/test-vm-instance &&
            rsync -avz --delete \
                --exclude target/ \
                --exclude .git/ \
                --exclude test-vm/ \
                --exclude test-vm-instance/ \
                -e "ssh -o StrictHostKeyChecking=no" \
                {workspace}/ guardian@172.16.0.2:/workspace/
            """

        display.set_current_step("sync_vm", "Syncing code to test VM")
        try:
            stdout, stderr = conn_manager.execute_command(sync_cmd)
            if stderr and "error" in stderr.lower():
                display.add_output(f"❌ Failed to sync to test VM: {stderr}", important=True)
                display.clear_current_step()
                update()
                return False
            display.add_output("✅ Code synced to test VM", important=True)
            display.clear_current_step()
            update()
            return True
        except Exception as e:
            display.add_output(f"❌ Test VM sync failed: {e}", important=True)
            display.clear_current_step()
            update()
            return False
