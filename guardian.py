#!/usr/bin/env python3
"""TEE-KMS CLI - Simple utilities for Firecracker VMs and testing"""

import asyncio
import json
import os
import subprocess
import sys
import glob
import time
import requests
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional

import aiohttp
import click
import requests_unixsocket

VM_DIR = Path.home() / ".tee-kms" / "vms"
VM_DIR.mkdir(parents=True, exist_ok=True)

NODES = [f"http://192.168.100.{10 + i}:8443" for i in range(5)]


class FirecrackerClient:
    """Simple Firecracker API client"""

    def __init__(self, socket_path: str = None):
        self.socket_path = socket_path
        self.session = requests_unixsocket.Session()

    def _make_request(self, socket_path: str, method: str, endpoint: str, data: Dict = None) -> Dict:
        """Make HTTP request to Firecracker API socket"""
        url = f"http+unix://{socket_path}{endpoint}"
        try:
            response = self.session.request(method, url, json=data, timeout=5)
            response.raise_for_status()
            return response.json() if response.content else {}
        except Exception as e:
            return {"error": str(e)}

    def discover_vms(self) -> List[Dict]:
        """Discover running Firecracker VMs by finding socket files"""
        vms = []

        # Common socket locations including tee-kms specific paths
        socket_patterns = [
            "/tmp/firecracker-*.socket",
            "/run/firecracker/*.socket",
            "/var/run/firecracker/*.socket",
            "~/.firecracker/*.socket",
            str(VM_DIR / "*/firecracker.socket"),  # tee-kms specific
        ]

        for pattern in socket_patterns:
            for socket_path in glob.glob(os.path.expanduser(pattern)):
                # Extract VM ID from socket path
                if "firecracker.socket" in socket_path:
                    # For paths like ~/.tee-kms/vms/node1/firecracker.socket
                    vm_id = Path(socket_path).parent.name
                else:
                    # For paths like /tmp/firecracker-node1.socket
                    vm_id = Path(socket_path).stem.replace("firecracker-", "").replace(".socket", "")
                    if not vm_id:
                        vm_id = Path(socket_path).stem

                # Try to get VM info
                config = self._make_request(socket_path, "GET", "/machine-config")
                vm_state = self._make_request(socket_path, "GET", "/vm")

                # Get process info for additional details
                process_info = self._get_process_info(socket_path)

                vm_info = {
                    "id": vm_id,
                    "name": vm_id,
                    "socket_path": socket_path,
                    "state": vm_state.get("state", "unknown"),
                    "cpu_count": config.get("vcpu_count", 0),
                    "memory_mb": config.get("mem_size_mib", 0),
                    "created_at": process_info.get("created_at"),
                    "pid": process_info.get("pid"),
                    "error": config.get("error") or vm_state.get("error"),
                }
                vms.append(vm_info)

        return vms

    def _get_process_info(self, socket_path: str) -> Dict:
        """Get process information for the Firecracker instance"""
        try:
            # Find process using the socket
            result = subprocess.run(["lsof", socket_path], capture_output=True, text=True)
            if result.returncode == 0:
                lines = result.stdout.strip().split("\n")[1:]  # Skip header
                for line in lines:
                    parts = line.split()
                    if len(parts) > 1:
                        pid = parts[1]
                        # Get process start time
                        ps_result = subprocess.run(["ps", "-o", "lstart=", "-p", pid], capture_output=True, text=True)
                        if ps_result.returncode == 0:
                            return {"pid": pid, "created_at": ps_result.stdout.strip()}
        except Exception:
            pass
        return {}

    def get_vm_details(self, vm_id: str) -> Dict:
        """Get detailed information about a specific VM"""
        vms = self.discover_vms()
        for vm in vms:
            if vm["id"] == vm_id or vm["name"] == vm_id:
                # Get additional details
                socket_path = vm["socket_path"]

                # Get all available info
                machine_config = self._make_request(socket_path, "GET", "/machine-config")
                vm_state = self._make_request(socket_path, "GET", "/vm")
                drives = self._make_request(socket_path, "GET", "/drives")
                network = self._make_request(socket_path, "GET", "/network-interfaces")

                vm.update(
                    {
                        "machine_config": machine_config,
                        "drives": drives,
                        "network_interfaces": network,
                        "boot_source": self._make_request(socket_path, "GET", "/boot-source"),
                    }
                )
                return vm

        return None

    def delete_vm(self, vm_id: str) -> bool:
        """Delete/stop a VM"""
        vm = self.get_vm_details(vm_id)
        if not vm:
            return False

        socket_path = vm["socket_path"]

        # Try graceful shutdown first
        result = self._make_request(socket_path, "PUT", "/actions", {"action_type": "SendCtrlAltDel"})

        if result.get("error"):
            # Force kill if graceful shutdown fails
            if vm.get("pid"):
                try:
                    subprocess.run(["kill", vm["pid"]], check=True)
                    return True
                except subprocess.CalledProcessError:
                    subprocess.run(["kill", "-9", vm["pid"]], check=True)
                    return True

        return True


def format_age(created_at_str: str) -> str:
    """Format age in kubectl style"""
    if not created_at_str:
        return "unknown"

    try:
        # Parse different date formats
        for fmt in ["%a %b %d %H:%M:%S %Y", "%Y-%m-%d %H:%M:%S"]:
            try:
                created_at = datetime.strptime(created_at_str.strip(), fmt)
                break
            except ValueError:
                continue
        else:
            return "unknown"

        delta = datetime.now() - created_at
        if delta.days > 0:
            return f"{delta.days}d"
        elif delta.seconds > 3600:
            return f"{delta.seconds // 3600}h"
        elif delta.seconds > 60:
            return f"{delta.seconds // 60}m"
        else:
            return f"{delta.seconds}s"
    except Exception:
        return "unknown"


def format_table(headers: List[str], rows: List[List[str]], no_headers: bool = False) -> str:
    """Format as tab-separated table"""
    if no_headers:
        return "\n".join(["\t".join(row) for row in rows])
    else:
        header_line = "\t".join(headers)
        data_lines = ["\t".join(row) for row in rows]
        return header_line + "\n" + "\n".join(data_lines)


def run_cmd(cmd, check=True):
    """Run shell command"""
    result = subprocess.run(cmd, capture_output=True, text=True)
    if check and result.returncode != 0:
        click.echo(f"Error: {result.stderr}", err=True)
        sys.exit(1)
    return result


@click.group()
def main():
    """TEE Key Management System CLI utilities"""
    pass


@main.command()
def install_firecracker():
    """Install Firecracker if not present"""
    if subprocess.run(["which", "firecracker"], capture_output=True).returncode == 0:
        click.echo("Firecracker already installed")
        return

    click.echo("Installing Firecracker...")
    run_cmd(
        [
            "curl",
            "-L",
            "-o",
            "/tmp/firecracker.tgz",
            "https://github.com/firecracker-microvm/firecracker/releases/latest/download/firecracker-v1.4.1-x86_64.tgz",
        ]
    )
    run_cmd(["tar", "-xzf", "/tmp/firecracker.tgz", "-C", "/tmp"])
    run_cmd(["sudo", "cp", "/tmp/release-v1.4.1-x86_64/firecracker-v1.4.1-x86_64", "/usr/local/bin/firecracker"])
    run_cmd(["sudo", "chmod", "+x", "/usr/local/bin/firecracker"])
    click.echo("✓ Firecracker installed")


@main.command()
def check_requirements():
    """Check system requirements for running VMs"""
    click.echo("Checking system requirements...")
    
    # Check Firecracker
    if subprocess.run(["which", "firecracker"], capture_output=True).returncode == 0:
        click.echo("✓ Firecracker installed")
    else:
        click.echo("✗ Firecracker not found. Run 'uv run tee-kms install-firecracker'")
    
    # Check KVM
    kvm_device = Path("/dev/kvm")
    if not kvm_device.exists():
        click.echo("✗ /dev/kvm not found. KVM virtualization is not available.")
        return
    
    try:
        with open(kvm_device, 'r+b'):
            pass
        click.echo("✓ KVM accessible")
    except PermissionError:
        click.echo("✗ KVM permission denied. Add user to kvm group:")
        click.echo("    sudo usermod -a -G kvm $USER")
        click.echo("    newgrp kvm")
    except Exception:
        click.echo("✓ KVM device exists")
    
    # Check nix-build results
    result_dir = Path(__file__).parent / "result"
    kernel_path = result_dir / "vmlinux"
    rootfs_path = result_dir / "rootfs.img"
    
    if kernel_path.exists():
        click.echo("✓ Kernel image available")
    else:
        click.echo("✗ Kernel image not found. Run 'nix-build nix/v0.1.0-tdx.nix'")
    
    if rootfs_path.exists():
        click.echo("✓ Root filesystem available")
    else:
        click.echo("✗ Root filesystem not found. Run 'nix-build nix/v0.1.0-tdx.nix'")
    
    click.echo("\nIf all requirements are met, you can run:")
    click.echo("  uv run tee-kms launch-cluster")


@main.command()
@click.argument("vm_id")
def launch_vm(vm_id):
    """Launch a single VM"""
    vm_path = VM_DIR / vm_id
    vm_path.mkdir(exist_ok=True)

    # Check KVM permissions
    kvm_device = Path("/dev/kvm")
    if not kvm_device.exists():
        click.echo("Error: /dev/kvm not found. KVM virtualization is not available.", err=True)
        sys.exit(1)
    
    try:
        # Test if we can access KVM
        with open(kvm_device, 'r+b'):
            pass
    except PermissionError:
        click.echo("Error: Permission denied accessing /dev/kvm.", err=True)
        click.echo("Fix: Add your user to the kvm group:", err=True)
        click.echo("  sudo usermod -a -G kvm $USER", err=True)
        click.echo("  newgrp kvm  # or logout and login again", err=True)
        sys.exit(1)
    except Exception:
        # Other errors are fine, we just need to check permissions
        pass

    # Use nix-build result paths
    result_dir = Path(__file__).parent / "result"
    kernel_path = result_dir / "vmlinux"
    rootfs_source = result_dir / "rootfs.img"
    
    # Check if nix-build results exist
    if not kernel_path.exists():
        click.echo(f"Error: Kernel not found at {kernel_path}. Run 'nix-build nix/v0.1.0-tdx.nix' first.", err=True)
        sys.exit(1)
    if not rootfs_source.exists():
        click.echo(f"Error: Rootfs not found at {rootfs_source}. Run 'nix-build nix/v0.1.0-tdx.nix' first.", err=True)
        sys.exit(1)

    # Copy rootfs to VM directory for writable access
    rootfs_path = vm_path / "rootfs.img"
    if not rootfs_path.exists():
        import shutil
        shutil.copy2(rootfs_source, rootfs_path)
        rootfs_path.chmod(0o644)  # Make it writable

    config = {
        "boot-source": {
            "kernel_image_path": str(kernel_path),
            "boot_args": "console=ttyS0 reboot=k panic=1 pci=off",
        },
        "drives": [
            {
                "drive_id": "rootfs",
                "path_on_host": str(rootfs_path),
                "is_root_device": True,
                "is_read_only": False,
            }
        ],
        "machine-config": {"vcpu_count": 2, "mem_size_mib": 2048, "smt": False},
    }

    with open(vm_path / "config.json", "w") as f:
        json.dump(config, f, indent=2)

    # Create log file with proper permissions
    log_path = vm_path / "firecracker.log"
    log_path.touch(exist_ok=True)
    
    proc = subprocess.Popen(
        [
            "firecracker",
            "--api-sock",
            str(vm_path / "firecracker.socket"),
            "--config-file",
            str(vm_path / "config.json"),
            "--log-path",
            str(log_path),
        ],
        cwd=vm_path,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    with open(vm_path / "firecracker.pid", "w") as f:
        f.write(str(proc.pid))

    click.echo(f"✓ VM {vm_id} launched (PID: {proc.pid})")


@main.command()
def launch_cluster():
    """Launch 5-node test cluster"""
    click.echo("Launching 5-node cluster...")
    for i in range(1, 6):
        ctx = click.get_current_context()
        ctx.invoke(launch_vm, vm_id=f"node{i}")


@main.command()
@click.argument("vm_id")
def stop_vm(vm_id):
    """Stop a VM"""
    pid_file = VM_DIR / vm_id / "firecracker.pid"
    if not pid_file.exists():
        click.echo(f"VM {vm_id} not found")
        return

    try:
        pid = int(pid_file.read_text().strip())
        os.kill(pid, 15)
        pid_file.unlink()
        click.echo(f"✓ Stopped VM {vm_id}")
    except OSError:
        click.echo(f"VM {vm_id} was not running")


@main.command()
def stop_cluster():
    """Stop entire cluster"""
    click.echo("Stopping cluster...")
    for i in range(1, 6):
        ctx = click.get_current_context()
        ctx.invoke(stop_vm, vm_id=f"node{i}")


@main.command()
def list_vms():
    """List running VMs"""
    click.echo("Running VMs:")
    for vm_dir in VM_DIR.iterdir():
        if vm_dir.is_dir():
            pid_file = vm_dir / "firecracker.pid"
            if pid_file.exists():
                pid = pid_file.read_text().strip()
                try:
                    os.kill(int(pid), 0)
                    status = "RUNNING"
                except (OSError, ValueError):
                    status = "STOPPED"
                click.echo(f"  {vm_dir.name}: {status} (PID: {pid})")


@main.group()
def test():
    """Run tests"""
    pass


@test.command("run")
@click.option("--suite", default="all", help="Test suite to run")
def test_run(suite):
    """Run pytest tests"""
    if suite == "all":
        cmd = ["python", "-m", "pytest", "tests/", "-v"]
    else:
        cmd = ["python", "-m", "pytest", f"tests/test_{suite}.py", "-v"]

    result = subprocess.run(cmd)
    sys.exit(result.returncode)


@test.command()
def health():
    """Quick health check of all nodes"""

    async def _health():
        async with aiohttp.ClientSession() as session:
            for i, node_url in enumerate(NODES, 1):
                try:
                    async with session.get(f"{node_url}/health", timeout=5) as resp:
                        if resp.status == 200:
                            click.echo(f"✓ node{i}: healthy")
                        else:
                            click.echo(f"✗ node{i}: unhealthy ({resp.status})")
                except Exception as e:
                    click.echo(f"✗ node{i}: {e}")

    asyncio.run(_health())


@main.group()
@click.option("--socket-path", help="Specific Firecracker socket path")
@click.option("--output", "-o", type=click.Choice(["table", "json"]), default="table")
@click.option("--no-headers", is_flag=True, help="Don't print headers ")
@click.pass_context
def fc(ctx, socket_path, output, no_headers):
    """kubectl-style CLI for Firecracker microVMs"""
    ctx.ensure_object(dict)
    ctx.obj["socket_path"] = socket_path
    ctx.obj["output"] = output
    ctx.obj["no_headers"] = no_headers
    ctx.obj["client"] = FirecrackerClient(socket_path)


@fc.command()
@click.argument("resource_type", type=click.Choice(["vms", "vm"]))
@click.argument("resource_name", required=False)
@click.pass_context
def get(ctx, resource_type, resource_name):
    """Get VMs (tee-kms fc get vms)"""
    client = ctx.obj["client"]

    if resource_name:
        # Get specific VM
        vm = client.get_vm_details(resource_name)
        if not vm:
            click.echo(f"VM '{resource_name}' not found", err=True)
            return
        vms = [vm]
    else:
        # List all VMs
        vms = client.discover_vms()

    if ctx.obj["output"] == "json":
        click.echo(json.dumps(vms, indent=2))
        return

    # Table format (default)
    headers = ["NAME", "STATE", "CPU", "MEMORY", "AGE", "PID"]
    rows = []

    for vm in vms:
        state = vm.get("state", "unknown").upper()
        if vm.get("error"):
            state = "ERROR"

        memory = f"{vm.get('memory_mb', 0)}Mi" if vm.get("memory_mb") else "unknown"
        age = format_age(vm.get("created_at", ""))
        pid = vm.get("pid", "unknown")

        rows.append(
            [vm.get("name", vm.get("id", "unknown")), state, str(vm.get("cpu_count", 0)), memory, age, str(pid)]
        )

    output = format_table(headers, rows, ctx.obj["no_headers"])
    click.echo(output)


@fc.command()
@click.argument("resource_type", type=click.Choice(["vm"]))
@click.argument("resource_name")
@click.pass_context
def describe(ctx, resource_type, resource_name):
    """Describe a VM in detail (tee-kms fc describe vm myvm)"""
    client = ctx.obj["client"]
    vm = client.get_vm_details(resource_name)

    if not vm:
        click.echo(f"VM '{resource_name}' not found", err=True)
        return

    if ctx.obj["output"] == "json":
        click.echo(json.dumps(vm, indent=2))
        return

    # Detailed text output
    click.echo(f"Name:           {vm.get('name', vm.get('id'))}")
    click.echo(f"ID:             {vm.get('id')}")
    click.echo(f"State:          {vm.get('state', 'unknown')}")
    click.echo(f"Socket Path:    {vm.get('socket_path')}")
    click.echo(f"PID:            {vm.get('pid', 'unknown')}")
    click.echo(f"CPU Count:      {vm.get('cpu_count', 0)}")
    click.echo(f"Memory:         {vm.get('memory_mb', 0)} MiB")
    click.echo(f"Created:        {vm.get('created_at', 'unknown')}")

    if vm.get("error"):
        click.echo(f"Error:          {vm['error']}")

    # Boot source info
    boot_source = vm.get("boot_source", {})
    if boot_source and not boot_source.get("error"):
        click.echo(f"\nBoot Source:")
        click.echo(f"  Kernel:       {boot_source.get('kernel_image_path', 'unknown')}")
        click.echo(f"  Boot Args:    {boot_source.get('boot_args', 'unknown')}")

    # Drives info
    drives = vm.get("drives", {})
    if drives and not drives.get("error"):
        click.echo(f"\nDrives:")
        if isinstance(drives, dict) and drives:
            for drive_id, drive_info in drives.items():
                click.echo(f"  {drive_id}:    {drive_info.get('path_on_host', 'unknown')}")

    # Network info
    network = vm.get("network_interfaces", {})
    if network and not network.get("error"):
        click.echo(f"\nNetwork Interfaces:")
        if isinstance(network, dict):
            for iface_id, iface_info in network.items():
                click.echo(f"  {iface_id}:    {iface_info}")


@fc.command()
@click.argument("resource_type", type=click.Choice(["vm"]))
@click.argument("resource_name")
@click.option("--force", is_flag=True, help="Force kill the VM process")
@click.pass_context
def delete(ctx, resource_type, resource_name, force):
    """Delete/stop a VM (tee-kms fc delete vm myvm)"""
    client = ctx.obj["client"]

    if client.delete_vm(resource_name):
        click.echo(f"VM '{resource_name}' deleted")
    else:
        click.echo(f"Failed to delete VM '{resource_name}'", err=True)


if __name__ == "__main__":
    main()
