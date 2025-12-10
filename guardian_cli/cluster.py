"""Multi-VM cluster management for integration testing"""

import click
import time
import subprocess
import sys
from typing import List, Optional
from .utils import load_config, remote_execute
from .qemu_bridge import (
    allocate_vm_config,
    launch_vm,
    kill_all_vms,
    list_running_vms,
    wait_for_ssh,
)


@click.group()
def cluster():
    """Manage multi-VM test clusters"""
    pass


@cluster.command()
@click.option("--nodes", "-n", default=5, help="Number of nodes to launch (default: 5)")
@click.option("--vm-type", default="test", help="VM type: test or dev (default: test)")
@click.option("--image-path", help="Path to VM disk image (optional, uses releases/test-vm.nix by default)")
def launch(nodes, vm_type, image_path):
    """Launch a multi-node test cluster"""
    config = load_config()

    # Determine image paths
    if not image_path:
        # Use test-vm.nix artifacts
        click.echo("🔨 Building test VM images...")
        build_cmd = "cd ~/nixos-tdx/releases && nix-build test-vm.nix"
        result = remote_execute(config, build_cmd)

        if result.returncode != 0:
            click.echo(f"❌ Failed to build test VM images: {result.stderr}")
            raise SystemExit(1)

        # Get nix store path
        result = remote_execute(config, "cd ~/nixos-tdx/releases && readlink -f result")
        if result.returncode != 0:
            click.echo(f"❌ Failed to get Nix store path: {result.stderr}")
            raise SystemExit(1)

        nix_store_path = result.stdout.strip()
        disk_path = f"{nix_store_path}/boot.img"
        bios_path = f"{nix_store_path}/OVMF_DEBUG.fd"
    else:
        disk_path = f"{image_path}/boot.img"
        bios_path = f"{image_path}/OVMF_DEBUG.fd"

    click.echo(f"🚀 Launching {nodes}-node cluster...")
    click.echo(f"   Type: {vm_type}")
    click.echo(f"   Disk: {disk_path}")

    # Kill any existing VMs first
    kill_all_vms(config, vm_type)
    time.sleep(2)

    # Launch VMs
    launched = []
    for i in range(nodes):
        vm_config = allocate_vm_config(
            vm_id=i,
            vm_type=vm_type,
            disk_path=disk_path,
            bios_path=bios_path,
        )

        click.echo(f"  Launching {vm_config.name} ({vm_config.ip_address})...")
        success, msg = launch_vm(config, vm_config, tdx_enabled=True)

        if not success:
            click.echo(f"  ❌ {msg}")
            # Cleanup on failure
            kill_all_vms(config, vm_type)
            raise SystemExit(1)

        launched.append(vm_config)
        time.sleep(1)  # Small delay between launches

    click.echo(f"\n✅ Cluster launched ({nodes} nodes)")
    click.echo("\n📋 Node Details:")
    for vm_config in launched:
        click.echo(f"  {vm_config.name:15} {vm_config.ip_address:15} (cid={vm_config.guest_cid})")

    click.echo("\n⏳ Waiting for nodes to boot (this may take 30-60s)...")

    # Wait for SSH on all nodes
    ready_count = 0
    for vm_config in launched:
        click.echo(f"  Checking {vm_config.name}...", nl=False)
        if wait_for_ssh(config, vm_config.ip_address, timeout=60):
            click.echo(" ✅ Ready")
            ready_count += 1
        else:
            click.echo(" ⚠️  Timeout (SSH not ready)")

    if ready_count == nodes:
        click.echo(f"\n🎉 All {nodes} nodes ready!")
    else:
        click.echo(f"\n⚠️  Only {ready_count}/{nodes} nodes responded")

    click.echo("\n🔗 SSH Tunnel Setup:")
    click.echo("   To access VMs from your laptop, run:")
    click.echo(f"   guardian cluster tunnel --nodes {nodes}")


@cluster.command()
@click.option("--nodes", "-n", default=5, help="Number of nodes (default: 5)")
@click.option("--vm-type", default="test", help="VM type: test or dev")
@click.option("--base-port", default=10000, help="Base port for SSH tunnels (default: 10000)")
def tunnel(nodes, vm_type, base_port):
    """Setup SSH tunnels to cluster VMs"""
    config = load_config()

    click.echo("🔗 Setting up SSH tunnels...")
    click.echo(f"   Remote: {config['remote']['host']}:{config['remote']['port']}")

    # Build SSH command with port forwards
    forwards = []
    for i in range(nodes):
        if vm_type == "test":
            ip = f"192.168.122.{20 + i}"
        else:
            ip = f"192.168.122.{10 + i}"

        local_port = base_port + i + 1
        forwards.append(f"-L {local_port}:{ip}:22")

    ssh_cmd = [
        "ssh",
        "-N",  # Don't execute remote command
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=60",
        "-p",
        str(config["remote"]["port"]),
        f"{config['remote']['user']}@{config['remote']['host']}",
    ] + forwards

    click.echo("\n📡 Tunnel mapping:")
    for i in range(nodes):
        if vm_type == "test":
            ip = f"192.168.122.{20 + i}"
        else:
            ip = f"192.168.122.{10 + i}"
        local_port = base_port + i + 1
        click.echo(f"   localhost:{local_port} → {ip}:22")

    click.echo("\n✅ Tunnels established. Press Ctrl+C to stop.")
    click.echo("\n💡 Usage from tests:")
    for i in range(nodes):
        local_port = base_port + i + 1
        click.echo(f"   ssh -p {local_port} root@localhost  # Node {i + 1}")

    try:
        subprocess.run(ssh_cmd)
    except KeyboardInterrupt:
        click.echo("\n\n🛑 Tunnels closed")


@cluster.command()
@click.option("--vm-type", type=click.Choice(["dev", "test", "all"]), default="test", help="VM type to kill")
def kill(vm_type):
    """Kill cluster VMs"""
    config = load_config()

    if vm_type == "all":
        vm_type = None

    click.echo(f"🛑 Stopping {vm_type or 'all'} VMs...")
    success, msg = kill_all_vms(config, vm_type)

    if success:
        click.echo(f"✅ {msg}")
    else:
        click.echo(f"❌ {msg}")
        raise SystemExit(1)


@cluster.command()
def status():
    """Show cluster status"""
    config = load_config()

    vms = list_running_vms(config)
    if vms:
        click.echo("🟢 Running VMs:")
        for vm in vms:
            click.echo(f"  {vm}")
    else:
        click.echo("⚪ No VMs running")


@cluster.command()
@click.option("--nodes", "-n", default=5, help="Number of nodes")
@click.option("--vm-type", default="test", help="VM type: test or dev")
def ips(nodes, vm_type):
    """Show IP addresses for cluster nodes"""
    click.echo("📋 Cluster IP Addresses:")

    for i in range(nodes):
        if vm_type == "test":
            ip = f"192.168.122.{20 + i}"
        else:
            ip = f"192.168.122.{10 + i}"

        click.echo(f"  Node {i + 1:2}: {ip}")
