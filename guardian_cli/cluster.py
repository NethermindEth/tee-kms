import click
import time
from .utils import load_config, remote_execute
from .vm import launch_vm, kill_all_vms, list_running_vms, wait_for_ssh, TEST_VM_BASE_IP


TEST_VM_IPS = [f"192.168.122.{20 + i}" for i in range(5)]
TEST_VM_MACS = [f"52:54:00:12:34:{20 + i:02x}" for i in range(5)]
TEST_VM_CIDS = [20 + i for i in range(5)]


def deploy_test_cluster(config, num_nodes: int = 5):
    """Deploy N-node test cluster in parallel."""
    result = remote_execute(config, "cd ~/nixos-tdx/releases && nix-build test-vm.nix", streaming=False)
    if result.returncode != 0:  # type: ignore
        raise Exception(f"Build failed: {result.stderr}")  # type: ignore

    result = remote_execute(config, "cd ~/nixos-tdx/releases && readlink -f result", streaming=False)
    if result.returncode != 0:  # type: ignore
        raise Exception(f"Failed to get Nix path: {result.stderr}")  # type: ignore

    nix_path = result.stdout.strip()  # type: ignore
    disk_path = f"{nix_path}/boot.img"
    bios_path = f"{nix_path}/OVMF_DEBUG.fd"

    kill_all_vms(config)
    time.sleep(2)

    print(f"Launching {num_nodes} test VMs...")
    for i in range(num_nodes):
        name = f"guardian-test-vm-{i}"
        ip = TEST_VM_IPS[i]
        mac = TEST_VM_MACS[i]
        cid = TEST_VM_CIDS[i]

        print(f"  Launching {name} ({ip})...")
        launch_vm(config, name, ip, mac, cid, disk_path, bios_path, tdx=True)
        time.sleep(1)

    print(f"\nCluster launched ({num_nodes} nodes)")
    print("\nNode IPs:")
    for i in range(num_nodes):
        print(f"  Node {i}: {TEST_VM_IPS[i]}")

    print("\nWaiting for SSH (may take 30-60s)...")
    ready_count = 0
    for i in range(num_nodes):
        print(f"  Checking node {i}...", end=" ")
        if wait_for_ssh(config, TEST_VM_IPS[i], timeout=60):
            print("ready")
            ready_count += 1
        else:
            print("timeout")

    if ready_count == num_nodes:
        print(f"\nAll {num_nodes} nodes ready")
    else:
        print(f"\nOnly {ready_count}/{num_nodes} ready")


@click.group()
def cluster():
    pass


@cluster.command()
@click.option("--nodes", "-n", default=5, help="Number of nodes (default: 5)")
def launch(nodes):
    """Launch test cluster"""
    config = load_config()
    deploy_test_cluster(config, nodes)


@cluster.command()
def kill():
    """Kill all VMs"""
    config = load_config()
    kill_all_vms(config)
    print("All VMs stopped")


@cluster.command()
def status():
    """Show cluster status"""
    config = load_config()

    vms = list_running_vms(config)
    if vms:
        print("Running VMs:")
        for vm in vms:
            print(f"  {vm}")
    else:
        print("No VMs running")
