"""
Shared cluster configuration utilities for Guardian tests.

Provides a unified ClusterConfig dataclass that computes VM properties
deterministically from a base IP address. The last byte of the MAC address
and CID always match the last byte of the IP address.

Example:
    Base IP: 192.168.122.20
    VM 0: IP=.20, MAC=52:54:00:12:34:14, CID=20
    VM 1: IP=.21, MAC=52:54:00:12:34:15, CID=21
    ...
"""

from dataclasses import dataclass
from typing import List, Optional


@dataclass
class ClusterConfig:
    """
    Unified cluster configuration with computed properties.

    All VM properties (IPs, MACs, CIDs, names) are computed deterministically
    from the base_ip parameter. This ensures consistency across all test types.

    Attributes:
        id: Cluster identifier (typically 0 for single-cluster-per-worker setup)
        base_ip: Base IP address (e.g., "192.168.122.20")
        cluster_size: Number of VMs in the cluster (default: 5)
        name: Human-readable cluster name (default: computed from id)
        bios_path: Path to BIOS file on remote host (absolute path from config)
        disk_path: Path to disk image on remote host (absolute path from config)
    """

    id: int
    base_ip: str
    cluster_size: int = 5
    name: Optional[str] = None
    bios_path: Optional[str] = None
    disk_path: Optional[str] = None

    def __post_init__(self):
        """Set default name if not provided."""
        if self.name is None:
            self.name = f"cluster-{self.id}"

    @property
    def base_octet(self) -> int:
        """Extract last octet from base IP (e.g., "192.168.122.20" → 20)."""
        return int(self.base_ip.split(".")[-1])

    @property
    def subnet_prefix(self) -> str:
        """Extract subnet prefix (e.g., "192.168.122.20" → "192.168.122")."""
        return ".".join(self.base_ip.split(".")[:3])

    def ip(self, index: int) -> str:
        """
        Get IP address for VM at given index.

        Args:
            index: VM index (0-based)

        Returns:
            IP address (e.g., "192.168.122.20" for index 0)
        """
        return f"{self.subnet_prefix}.{self.base_octet + index}"

    def mac(self, index: int) -> str:
        """
        Get MAC address for VM at given index.

        The last byte of the MAC matches the last byte of the IP address.

        Args:
            index: VM index (0-based)

        Returns:
            MAC address (e.g., "52:54:00:12:34:14" for IP ending in .20)
        """
        return f"52:54:00:12:34:{self.base_octet + index:02x}"

    def cid(self, index: int) -> int:
        """
        Get vsock CID for VM at given index.

        The CID matches the last byte of the IP address.

        Args:
            index: VM index (0-based)

        Returns:
            vsock CID (e.g., 20 for IP ending in .20)
        """
        return self.base_octet + index

    def name_for_vm(self, index: int) -> str:
        """
        Get process name for VM at given index.

        Args:
            index: VM index (0-based)

        Returns:
            VM process name (e.g., "guardian-test-vm-0")
        """
        return f"guardian-test-vm-{index}"

    # Convenience methods for generating lists of properties

    def ips(self, count: Optional[int] = None) -> List[str]:
        """
        Get list of IP addresses.

        Args:
            count: Number of IPs to generate (default: cluster_size)

        Returns:
            List of IP addresses
        """
        count = count or self.cluster_size
        return [self.ip(i) for i in range(count)]

    def macs(self, count: Optional[int] = None) -> List[str]:
        """
        Get list of MAC addresses.

        Args:
            count: Number of MACs to generate (default: cluster_size)

        Returns:
            List of MAC addresses
        """
        count = count or self.cluster_size
        return [self.mac(i) for i in range(count)]

    def cids(self, count: Optional[int] = None) -> List[int]:
        """
        Get list of vsock CIDs.

        Args:
            count: Number of CIDs to generate (default: cluster_size)

        Returns:
            List of vsock CIDs
        """
        count = count or self.cluster_size
        return [self.cid(i) for i in range(count)]

    def names(self, count: Optional[int] = None) -> List[str]:
        """
        Get list of VM process names.

        Args:
            count: Number of names to generate (default: cluster_size)

        Returns:
            List of VM process names
        """
        count = count or self.cluster_size
        return [self.name_for_vm(i) for i in range(count)]

    def all_ips(self, total_ips: int = 10) -> List[str]:
        """
        Get all allocated IPs for this cluster (typically 10 per worker).

        Args:
            total_ips: Total number of IPs allocated (default: 10)

        Returns:
            List of all allocated IP addresses
        """
        return [self.ip(i) for i in range(total_ips)]


def create_cluster_config_for_worker(
    worker_index: int, cluster_id: int = 0, workspace_path: Optional[str] = None
) -> ClusterConfig:
    """
    Create a ClusterConfig for a given worker and cluster.

    IP allocation per worker:
    - Worker 0: 192.168.122.20-29 (10 IPs)
    - Worker 1: 192.168.122.30-39 (10 IPs)
    - Worker 2: 192.168.122.40-49 (10 IPs)
    ...

    Args:
        worker_index: Worker index (0-based)
        cluster_id: Cluster ID within worker (default: 0)
        workspace_path: Workspace base path on remote host (from config["paths"]["workspace"])
                       If None, paths must be set manually before use

    Returns:
        ClusterConfig instance
    """
    base_octet = 20 + (worker_index * 10)
    base_ip = f"192.168.122.{base_octet}"

    # Set paths from workspace if provided
    bios_path = None
    disk_path = None
    if workspace_path:
        bios_path = f"{workspace_path}/test-vm-result/OVMF_DEBUG.fd"
        disk_path = f"{workspace_path}/test-vm-result/boot.img"

    return ClusterConfig(
        id=cluster_id,
        base_ip=base_ip,
        name=f"worker-{worker_index}-cluster-{cluster_id}",
        bios_path=bios_path,
        disk_path=disk_path,
    )
