"""
VM control commands

Provides commands to manipulate running VMs:
- Kill/restart VM processes
- Network partition simulation (disconnect/reconnect)
"""

import click
import json
import time
from pathlib import Path
from typing import Optional


@click.group()
def vm():
    """Control and manipulate VMs for testing"""
    pass


@vm.command()
@click.option("--target", "-t", required=True, help="Target IP (e.g., '20', '192.168.122.20')")
@click.option("--bios", "-b", help="BIOS path (default: workspace/test-vm-result/OVMF_DEBUG.fd)")
@click.option("--disk", "-d", help="Disk image path (default: workspace/test-vm-result/boot.img)")
@click.option("--memory", "-m", default="8G", help="Memory allocation (default: 8G)")
@click.option("--cpus", "-c", default=4, type=int, help="Number of CPUs (default: 4)")
def launch(target, bios, disk, memory, cpus):
    """Launch a test VM

    The --target flag accepts either a full IP address or just the last octet.
    MAC address and vsock CID are automatically derived from the IP address.

    Examples:
        guardian vm launch --target 20                 # Launch VM at 192.168.122.20
        guardian vm launch -t 192.168.122.21           # Launch VM at .21
        guardian vm launch -t 22                       # Launch VM at .22
        guardian vm launch -t 20 --memory 6G --cpus 3  # Custom resources
    """
    from guardian_cli.utils import load_config
    from guardian_cli.utils.vm import launch_vm, parse_vm_target

    config = load_config()
    workspace = config["paths"]["workspace"]

    # Parse target to get VM parameters
    vm = parse_vm_target(target)

    # Set default paths
    bios_path = bios or f"{workspace}/test-vm-result/OVMF_DEBUG.fd"
    disk_path = disk or f"{workspace}/test-vm-result/boot.img"

    click.echo(f"🚀 Launching {vm.name} (IP: {vm.ip}, MAC: {vm.mac}, CID: {vm.cid}, memory={memory}, cpus={cpus})...")

    try:
        launch_vm(
            config,
            name=vm.name,
            mac=vm.mac,
            ip=vm.ip,
            cid=vm.cid,
            bios_path=bios_path,
            disk_path=disk_path,
            memory=memory,
            cpus=cpus,
        )
        click.echo(f"✅ {vm.name} launched successfully")
    except Exception as e:
        click.echo(f"❌ Failed to launch {vm.name}: {e}", err=True)
        raise SystemExit(1)


@vm.command()
@click.option("--all", "-a", is_flag=True, help="Kill all test VMs")
@click.option("--target", "-t", help="Target VM IP or last octet (e.g., '20', '192.168.122.20')")
def kill(all, target):
    """Kill VM process(es) (SIGKILL)

    Examples:
        guardian vm kill --all                        # Kill all test VMs
        guardian vm kill --target 20                  # Kill VM at 192.168.122.20
        guardian vm kill -t 192.168.122.21            # Kill VM at .21
    """
    from guardian_cli.utils import load_config, remote_execute
    from guardian_cli.utils.vm import parse_vm_target

    config = load_config()

    if all:
        click.echo("💀 Killing all test VMs...")
        remote_execute(config, "pkill -9 -f 'guardian-test-vm'", streaming=False, raise_on_nonzero=False)
        click.echo("✅ All test VMs killed")
    elif target:
        vm = parse_vm_target(target)
        click.echo(f"💀 Killing {vm.name} at {vm.ip}...")
        remote_execute(config, f"pkill -9 -f '{vm.name}'", streaming=False, raise_on_nonzero=False)
        click.echo(f"✅ {vm.name} killed")
    else:
        click.echo("❌ Must specify --all or --target", err=True)
        raise SystemExit(1)


@vm.command()
@click.option("--target", "-t", required=True, help="Target VM IP to isolate")
@click.option("--from", "from_ip", help="Specific peer to disconnect from (optional)")
@click.option(
    "--direction",
    type=click.Choice(["send", "recv", "both"]),
    default="both",
    help="Direction to block: send (outbound), recv (inbound), or both",
)
def disconnect(target, from_ip, direction):
    """Disconnect VM from network (simulate network partition)

    Uses iptables to block network traffic to/from a VM.

    Examples:
        # Completely isolate VM
        guardian vm disconnect --target 192.168.122.20

        # Block specific peer-to-peer connection
        guardian vm disconnect --target 192.168.122.20 --from 192.168.122.21

        # Block only outbound traffic
        guardian vm disconnect --target 192.168.122.20 --direction send
    """
    from guardian_cli.utils import load_config, remote_execute

    config = load_config()

    if from_ip:
        click.echo(f"🔌 Disconnecting {target} from {from_ip} ({direction})...")
    else:
        click.echo(f"🔌 Disconnecting {target} from network ({direction})...")

    # Build iptables rules
    rules = []

    if from_ip is None:  # Complete isolation - block all traffic to/from target
        if direction in ["both", "send"]:  # Block outbound from target (target trying to send)
            rules.append(f"iptables -I FORWARD -s {target} -j DROP")

        if direction in ["both", "recv"]:  # Block inbound to target (others trying to reach target)
            rules.append(f"iptables -I FORWARD -d {target} -j DROP")
    else:  # Specific peer-to-peer disconnection
        if direction in ["both", "send"]:  # Block from_ip → target
            rules.append(f"iptables -I FORWARD -s {from_ip} -d {target} -j DROP")

        if direction in ["both", "recv"]:  # Block target → from_ip
            rules.append(f"iptables -I FORWARD -s {target} -d {from_ip} -j DROP")

    for rule in rules:
        remote_execute(config, rule, streaming=False, raise_on_nonzero=False)

    click.echo(f"✅ Network disconnected ({len(rules)} iptables rules applied)")


@vm.command()
@click.option("--target", "-t", required=True, help="Target VM IP to reconnect")
def reconnect(target):
    """Reconnect VM to network (restore connectivity)

    Removes all iptables rules affecting the target VM to restore network connectivity.

    Examples:
        guardian vm reconnect --target 192.168.122.20
    """
    from guardian_cli.utils import load_config, remote_execute

    config = load_config()
    click.echo(f"🔗 Reconnecting {target}...")

    # Remove all iptables rules affecting this target (both source and destination)
    commands = [
        f"iptables -D FORWARD -s {target} -j DROP 2>/dev/null || true",
        f"iptables -D FORWARD -d {target} -j DROP 2>/dev/null || true",
    ]

    for cmd in commands:
        remote_execute(config, cmd, streaming=False, raise_on_nonzero=False)

    click.echo(f"✅ VM reconnected")


@vm.command("read-measurements")
def read_measurements():
    """Read TDX measurements from global cache for current workspace's boot.img.

    Computes the SHA256 hash of the workspace's boot.img, looks up measurements
    in the global cache (/tmp/guardian-rtmr-cache/{hash}/), and prints the
    raw tdx-info output to stdout.

    This command is designed for use by pytest fixtures to load measurements
    without needing to know the boot image hash.

    Examples:
        guardian vm read-measurements              # Print measurements to stdout
        guardian vm read-measurements | grep RTMR  # Filter for RTMR lines
    """
    import sys
    from guardian_cli.utils import load_config, remote_execute

    config = load_config()
    workspace = config["paths"]["workspace"]
    boot_image = f"{workspace}/test-vm-result/boot.img"
    cache_dir = "/tmp/guardian-rtmr-cache"

    # Compute boot image hash
    result = remote_execute(
        config,
        f"sha256sum {boot_image} | cut -d' ' -f1",
        streaming=False,
        raise_on_nonzero=True,
    )
    boot_hash = result.stdout.strip()

    # Read from cache
    cache_file = f"{cache_dir}/{boot_hash}/measurements.txt"
    result = remote_execute(
        config,
        f"cat {cache_file}",
        streaming=False,
        raise_on_nonzero=False,
    )

    if result.returncode != 0:
        click.echo(f"❌ Measurements not found in cache for boot.img hash {boot_hash[:16]}...", err=True)
        click.echo(f"   Cache file: {cache_file}", err=True)
        click.echo(
            f"   Run 'guardian test integration' or 'guardian test bootstrap' to extract measurements first.", err=True
        )
        sys.exit(1)

    # Print raw measurements to stdout (for pytest to capture)
    click.echo(result.stdout, nl=False)
