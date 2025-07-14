"""Main CLI interface for Guardian"""

import click
import subprocess
import tempfile
import os
from .setup import GuardianSetup
from .config import GuardianConfig
from .connection_manager import get_connection_manager

# Test VM constants
TEST_VM_NAME = "test-vm"
TEST_VM_IP = "192.168.100.50"


@click.group()
def cli():
    """Guardian - TDX Development CLI"""
    pass


@cli.command()
def setup():
    """Interactive setup wizard"""
    setup_wizard = GuardianSetup()
    setup_wizard.run_setup()


@cli.command()
def config():
    """Show current configuration"""
    config_manager = GuardianConfig()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    click.echo(f"Host: {config['remote']['host']}")
    click.echo(f"User: {config['remote']['username']}")
    click.echo(f"Workspace: {config['paths']['workspace']}")


def sync_and_ensure_test_vm():
    """Sync code and ensure test VM is running"""
    config_manager = GuardianConfig()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    # Sync current state to remote
    if not sync_current_state():
        return False

    # Check if VM files exist, if not we'll copy them from local
    build_cmd = f"""
    cd {workspace} &&
    if [ ! -f test-vm-files/vmlinux ]; then
        echo "📦 VM files not found on remote, will copy from local build"
    else
        echo "✅ VM files already exist on remote"
    fi
    """

    stdout, stderr = conn_manager.execute_command(build_cmd)
    if stderr and "error" in stderr.lower():
        click.echo(f"❌ Failed to build test VM: {stderr}")
        return False

    # Set up and start TDX test VM if not running
    setup_cmd = f"""
    mkdir -p {workspace}/test-vm-instance &&
    cd {workspace}/test-vm-instance &&
    
    # Copy VM files if not present
    if [ ! -f vmlinux ]; then
        cp {workspace}/test-vm-files/vmlinux . &&
        cp {workspace}/test-vm-files/initramfs.gz . &&
        cp {workspace}/test-vm-files/launch-tdx-vm.sh . &&
        
        # Download and setup minimal Alpine Linux rootfs
        echo "🔨 Creating TDX rootfs image..." &&
        if [ ! -f alpine-minirootfs.tar.gz ]; then
            wget -O alpine-minirootfs.tar.gz https://dl-cdn.alpinelinux.org/alpine/v3.19/releases/x86_64/alpine-minirootfs-3.19.1-x86_64.tar.gz
        fi &&
        
        # Create filesystem image
        dd if=/dev/zero of=rootfs.img bs=1M count=2048 &&
        mkfs.ext4 -F rootfs.img &&
        
        # Mount and extract Alpine
        mkdir -p rootfs_mount &&
        sudo mount -o loop rootfs.img rootfs_mount &&
        sudo tar -xzf alpine-minirootfs.tar.gz -C rootfs_mount &&
        
        # Setup Alpine for TDX testing
        sudo chroot rootfs_mount /bin/sh -c "
            # Setup package manager
            echo 'http://dl-cdn.alpinelinux.org/alpine/v3.19/main' > /etc/apk/repositories &&
            echo 'http://dl-cdn.alpinelinux.org/alpine/v3.19/community' >> /etc/apk/repositories &&
            apk update &&
            
            # Install essential packages
            apk add openssh-server rsync bash curl wget git build-base openrc &&
            
            # Setup SSH
            ssh-keygen -A &&
            mkdir -p /home/guardian/.ssh &&
            adduser -D -s /bin/bash guardian &&
            echo 'guardian:guardian' | chpasswd &&
            
            # Create workspace
            mkdir -p /workspace &&
            chown guardian:guardian /workspace &&
            
            # Setup SSH to start automatically
            rc-update add sshd default &&
            
            # Create a simple init script that starts SSH
            cat > /sbin/init << 'INIT_EOF'
#!/bin/sh
# Mount essential filesystems
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev

# Start SSH daemon
/usr/sbin/sshd -D
INIT_EOF
            chmod +x /sbin/init
        " &&
        
        # Copy SSH key
        sudo cp vm_key.pub rootfs_mount/home/guardian/.ssh/authorized_keys &&
        sudo chown -R 1000:1000 rootfs_mount/home/guardian/.ssh &&
        sudo chmod 600 rootfs_mount/home/guardian/.ssh/authorized_keys &&
        
        # Install Rust in the VM
        sudo chroot rootfs_mount /bin/su - guardian -c "
            curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y &&
            source ~/.cargo/env &&
            rustup default stable
        " &&
        
        # Unmount
        sudo umount rootfs_mount &&
        rmdir rootfs_mount &&
        
        # Generate SSH key for VM
        ssh-keygen -t rsa -b 2048 -f vm_key -N "" -C "test-vm"
    fi &&
    
    # Start TDX VM if not running
    if [ ! -f qemu.pid ] || ! kill -0 $(cat qemu.pid) 2>/dev/null; then
        echo "🚀 Starting TDX test VM..." &&
        ./launch-tdx-vm.sh > qemu.log 2>&1 &
        echo $! > qemu.pid &&
        
        # Wait for SSH to be ready (QEMU forwards port 2222 to guest port 22)
        for i in {{1..30}}; do
            if ssh -o ConnectTimeout=2 -o StrictHostKeyChecking=no -i vm_key -p 2222 guardian@localhost "echo 'TDX VM Ready'" 2>/dev/null; then
                echo "✅ TDX test VM ready"
                break
            fi
            sleep 2
        done
    fi
    """

    try:
        for line in conn_manager.execute_command_streaming(setup_cmd):
            click.echo(line)
    except Exception as e:
        click.echo(f"❌ Failed to setup test VM: {e}")
        return False

    # Sync workspace to TDX test VM
    sync_cmd = f"""
    cd {workspace}/test-vm-instance &&
    rsync -avz --delete \
        --exclude target/ \
        --exclude .git/ \
        --exclude test-vm/ \
        --exclude test-vm-instance/ \
        -e "ssh -o StrictHostKeyChecking=no -i vm_key -p 2222" \
        {workspace}/ guardian@localhost:/workspace/
    """

    try:
        stdout, stderr = conn_manager.execute_command(sync_cmd)
        if stderr and "error" in stderr.lower():
            click.echo(f"❌ Failed to sync to test VM: {stderr}")
            return False
        click.echo("✅ Code synced to test VM")
        return True
    except Exception as e:
        click.echo(f"❌ Test VM sync failed: {e}")
        return False


@cli.command()
@click.argument("command", nargs=-1)
def ssh(command):
    """SSH into test VM for debugging"""
    config_manager = GuardianConfig()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return

    config = config_manager.get()
    conn_manager = get_connection_manager(config)
    workspace = config["paths"]["workspace"]

    # Ensure test VM is running and synced
    if not sync_and_ensure_test_vm():
        return

    if command:
        # Execute single command
        cmd_str = " ".join(command)
        ssh_cmd = f"""
        cd {workspace}/test-vm-instance &&
        ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no -i vm_key -p 2222 guardian@localhost "{cmd_str}"
        """

        try:
            for line in conn_manager.execute_command_streaming(ssh_cmd):
                click.echo(line)
        except Exception as e:
            click.echo(f"❌ Command failed: {e}")
    else:
        # Interactive SSH session
        ssh_cmd = f"ssh -o StrictHostKeyChecking=no -i {workspace}/test-vm-instance/vm_key -p 2222 guardian@localhost"

        try:
            result = subprocess.run(
                [
                    "ssh",
                    "-t",
                    "-i",
                    config["remote"]["ssh_key"],
                    f"{config['remote']['username']}@{config['remote']['host']}",
                    ssh_cmd,
                ]
            )
            if result.returncode != 0:
                click.echo(f"❌ SSH session failed")
        except Exception as e:
            click.echo(f"❌ SSH failed: {e}")


# Test Commands
@cli.group()
def test():
    """Test execution"""
    pass


def sync_current_state():
    """Send current git state to remote (including uncommitted changes)"""
    config_manager = GuardianConfig()
    if not config_manager.exists():
        click.echo("❌ Not configured. Run 'guardian setup' first.")
        return False

    config = config_manager.get()
    remote = config["remote"]
    workspace = config["paths"]["workspace"]
    conn_manager = get_connection_manager(config)

    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            bundle_path = os.path.join(temp_dir, "current.bundle")

            # Check if we're in a git repository
            result = subprocess.run(["git", "rev-parse", "--git-dir"], capture_output=True, text=True)
            if result.returncode != 0:
                click.echo("❌ Not in a git repository")
                return False

            # Check if there are any changes to stage
            status_result = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True)
            has_changes = bool(status_result.stdout.strip())

            if has_changes:
                # Stage all changes temporarily to include uncommitted changes
                subprocess.run(["git", "add", "."], check=True)

                # Create a temporary commit with staged changes
                subprocess.run(["git", "commit", "-m", "temp commit for sync"], check=True)

                # Create bundle with current state (including uncommitted changes)
                result = subprocess.run(
                    ["git", "bundle", "create", bundle_path, "HEAD"], capture_output=True, text=True
                )

                # Reset to previous state (remove the temporary commit)
                subprocess.run(["git", "reset", "HEAD~1"], check=True)
            else:
                # No uncommitted changes, just create bundle from HEAD
                result = subprocess.run(
                    ["git", "bundle", "create", bundle_path, "HEAD"], capture_output=True, text=True
                )

            if result.returncode != 0:
                click.echo(f"❌ Failed to create git bundle: {result.stderr}")
                return False

            # Transfer bundle to remote
            scp_cmd = [
                "scp",
                "-i",
                remote["ssh_key"],
                bundle_path,
                f"{remote['username']}@{remote['host']}:/tmp/current.bundle",
            ]

            result = subprocess.run(scp_cmd, capture_output=True, text=True)
            if result.returncode != 0:
                click.echo(f"❌ Failed to transfer bundle: {result.stderr}")
                return False

            # Initialize workspace if it doesn't exist
            init_cmd = f"""
            if [ ! -d {workspace}/.git ]; then
                mkdir -p {workspace}
                cd {workspace}
                git init 2>/dev/null
                git config user.email "guardian@localhost"
                git config user.name "Guardian CLI"
            fi
            """

            stdout, stderr = conn_manager.execute_command(init_cmd)
            if stderr and "already exists" not in stderr and "error" in stderr.lower():
                click.echo(f"❌ Failed to initialize workspace: {stderr}")
                return False

            # Extract bundle and update workspace
            update_cmd = f"""
            cd {workspace} &&
            git fetch /tmp/current.bundle master:temp-master &&
            git checkout temp-master &&
            git branch -D master 2>/dev/null || true &&
            git checkout -b master &&
            git branch -D temp-master &&
            rm /tmp/current.bundle
            """

            stdout, stderr = conn_manager.execute_command(update_cmd)
            if stderr and "error" in stderr.lower():
                click.echo(f"❌ Failed to update workspace: {stderr}")
                return False

            # Copy VM files if they exist locally and don't exist on remote
            if os.path.exists("test-vm"):
                vm_files_cmd = f"""
                cd {workspace} &&
                if [ ! -f test-vm-files/vmlinux ]; then
                    echo "📦 Copying VM files to remote..."
                    mkdir -p test-vm-files &&
                    chmod 755 test-vm-files
                fi
                """
                conn_manager.execute_command(vm_files_cmd)

                # Copy each VM file individually
                vm_files = ["vmlinux", "initramfs.gz", "launch-tdx-vm.sh"]
                for vm_file in vm_files:
                    local_path = f"test-vm/{vm_file}"
                    if os.path.exists(local_path):
                        scp_vm_cmd = [
                            "scp",
                            "-i",
                            remote["ssh_key"],
                            local_path,
                            f"{remote['username']}@{remote['host']}:{workspace}/test-vm-files/{vm_file}",
                        ]
                        result = subprocess.run(scp_vm_cmd, capture_output=True, text=True)
                        if result.returncode != 0:
                            click.echo(f"⚠️  Failed to copy {vm_file}: {result.stderr}")

            return True

    except subprocess.CalledProcessError as e:
        click.echo(f"❌ Git operation failed: {e}")
        return False
    except Exception as e:
        click.echo(f"❌ Sync failed: {e}")
        return False


@test.command()
def unit():
    """Run Rust unit tests in TDX test VM"""
    click.echo("🧪 Running unit tests in TDX test VM...")

    # Ensure test VM is running and synced
    if not sync_and_ensure_test_vm():
        return

    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    # Run tests in TDX test VM
    test_cmd = f"""
    cd {workspace}/test-vm-instance &&
    ssh -o StrictHostKeyChecking=no -i vm_key -p 2222 guardian@localhost "cd /workspace && cargo test --workspace"
    """

    try:
        for line in conn_manager.execute_command_streaming(test_cmd):
            click.echo(line)
    except Exception as e:
        click.echo(f"❌ Unit tests failed: {e}")


@test.command()
@click.option("--file", help="Specific test file to run")
def integration(file):
    """Run Python integration tests against production cluster"""
    click.echo("🧪 Running integration tests against production cluster...")

    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    # Sync code to remote
    if not sync_current_state():
        return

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

    try:
        for line in conn_manager.execute_command_streaming(cmd):
            click.echo(line)
    except Exception as e:
        click.echo(f"❌ Integration tests failed: {e}")


@test.command()
@click.option("--file", help="Specific chaos test file to run")
def chaos(file):
    """Run chaos tests against production cluster"""
    click.echo("🧪 Running chaos tests against production cluster...")

    config_manager = GuardianConfig()
    conn_manager = get_connection_manager(config_manager.get())
    workspace = config_manager.get_paths_config()["workspace"]

    # Sync code to remote
    if not sync_current_state():
        return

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

    try:
        for line in conn_manager.execute_command_streaming(cmd):
            click.echo(line)
    except Exception as e:
        click.echo(f"❌ Chaos tests failed: {e}")


if __name__ == "__main__":
    cli()
