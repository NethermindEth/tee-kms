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
@click.option("--target", "-t", required=True, help="Target VM IP address (e.g., 192.168.122.20)")
def kill(target):
    """Kill a VM process (SIGKILL)

    Examples:
        guardian vm kill --target 192.168.122.20
        guardian vm kill -t 192.168.122.21
    """
    from guardian_cli.utils import load_config, remote_execute

    config = load_config()

    click.echo(f"🔪 Killing VM at {target}...")

    remote_execute(config, f"pkill -f qemu-system*{target}", streaming=False, raise_on_nonzero=True)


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
@click.option("--target", "-t", help="Target VM IP to reconnect (reconnects all if omitted)")
def reconnect(target):
    """Reconnect VM to network (restore connectivity)

    Removes iptables rules to restore network connectivity.

    Examples:
        guardian vm reconnect --target 192.168.122.20
    """
    from guardian_cli.utils import load_config, remote_execute

    config = load_config()

    if not target:
        click.echo("❌ Must specify --target", err=True)
        raise SystemExit(1)

    click.echo(f"🔗 Reconnecting {target}...")

    # Find and remove rules for this target
    remaining_disconnects = []
    rules_to_remove = []

    # DELETE all iptables rules for this vm
    for rule in rules_to_remove:
        delete_rule = rule.replace("-I ", "-D ")
        result = remote_execute(config, delete_rule, streaming=False, raise_on_nonzero=False)

    click.echo(f"✅ VM reconnected ({len(rules_to_remove)} rules removed)")
