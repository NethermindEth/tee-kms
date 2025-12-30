"""
TDX Measurement extraction and caching utilities.

Provides functions to extract RTMR measurements from VM images and cache them
based on image hash for performance.
"""

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Dict, Optional

import yaml

logger = logging.getLogger("guardian.measurements")


def compute_image_hash(image_path: Path) -> str:
    """
    Compute SHA256 hash of boot image for caching.

    Args:
        image_path: Path to boot.img

    Returns:
        Hex string of SHA256 hash (first 16 chars)
    """
    hasher = hashlib.sha256()
    with open(image_path, "rb") as f:
        # Read in chunks for large files
        while chunk := f.read(8192):
            hasher.update(chunk)
    return hasher.hexdigest()[:16]


def get_measurements_cache_path(workspace_path: str) -> Path:
    """
    Get path to measurements cache directory.

    Args:
        workspace_path: Workspace base path (absolute path from config)

    Returns:
        Path to cache directory
    """
    cache_dir = Path(workspace_path) / ".measurements-cache"
    return cache_dir


def load_cached_measurements(image_hash: str, workspace_path: str) -> Optional[Dict[str, str]]:
    """
    Load cached measurements for given image hash.

    Args:
        image_hash: Hash of boot image
        workspace_path: Workspace base path (absolute path from config)

    Returns:
        Dict with rtmr0-3 keys, or None if not cached
    """
    cache_dir = get_measurements_cache_path(workspace_path)
    cache_file = cache_dir / f"{image_hash}.json"

    if not cache_file.exists():
        logger.debug(f"No cache found for image hash {image_hash}")
        return None

    try:
        with open(cache_file, "r") as f:
            measurements = json.load(f)

        # Validate cache has all required fields
        required_keys = ["rtmr0", "rtmr1", "rtmr2", "rtmr3"]
        if all(key in measurements for key in required_keys):
            logger.info(f"✅ Using cached measurements for image {image_hash}")
            return measurements
        else:
            logger.warning(f"Cache file incomplete, will re-extract")
            return None

    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"Failed to load cache: {e}")
        return None


def save_measurements_cache(image_hash: str, measurements: Dict[str, str], workspace_path: str):
    """
    Save measurements to cache.

    Args:
        image_hash: Hash of boot image
        measurements: Dict with rtmr0-3 keys
        workspace_path: Workspace base path (absolute path from config)
    """
    cache_dir = get_measurements_cache_path(workspace_path)
    cache_dir.mkdir(parents=True, exist_ok=True)

    cache_file = cache_dir / f"{image_hash}.json"

    try:
        with open(cache_file, "w") as f:
            json.dump(measurements, f, indent=2)
        logger.info(f"✅ Cached measurements for image {image_hash}")
    except OSError as e:
        logger.warning(f"Failed to save cache (non-fatal): {e}")


def parse_tdx_info_output(output: str) -> Dict[str, str]:
    """
    Parse tdx-info output into RTMR measurements dict.

    Expected format:
        rtmr0: 0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000
        rtmr1: 1111111111111111111111111111111111111111111111111111111111111111111111111111111111111111111111111111
        rtmr2: 2222222222222222222222222222222222222222222222222222222222222222222222222222222222222222222222222222
        rtmr3: 3333333333333333333333333333333333333333333333333333333333333333333333333333333333333333333333333333

    Args:
        output: Raw output from tdx-info command

    Returns:
        Dict with rtmr0, rtmr1, rtmr2, rtmr3 keys

    Raises:
        ValueError: If output cannot be parsed or RTMRs are invalid
    """
    measurements = {}

    for line in output.split("\n"):
        line = line.strip()
        if not line or not line.startswith("rtmr"):
            continue

        match = re.match(r"(rtmr[0-3]):\s*([0-9a-fA-F]+)", line)
        if match:
            key, value = match.groups()
            measurements[key] = value.lower()

    # Validate we got all 4 RTMRs
    required_keys = ["rtmr0", "rtmr1", "rtmr2", "rtmr3"]
    missing = [k for k in required_keys if k not in measurements]
    if missing:
        raise ValueError(f"Missing RTMRs in output: {missing}")

    # Validate each RTMR is 96 hex characters (48 bytes)
    for key, value in measurements.items():
        if len(value) != 96:
            raise ValueError(f"{key} has invalid length: {len(value)} (expected 96 hex chars)")
        if not re.match(r"^[0-9a-f]{96}$", value):
            raise ValueError(f"{key} contains invalid characters (expected hex)")

    return measurements


def extract_measurements_with_cache(
    config: dict,
    boot_image_path: str,
    extract_script_path: str,
    workspace_path: str,
    force_extract: bool = False,
    progress=None,
) -> Dict[str, str]:
    """
    Extract TDX measurements from boot image, using cache when possible.

    Args:
        config: Guardian config
        boot_image_path: Path to boot.img on remote host (absolute path)
        extract_script_path: Path to extract-tdx-measurements script on remote host (absolute path)
        workspace_path: Workspace base path on remote host (absolute path from config)
        force_extract: If True, skip cache and always extract

    Returns:
        Dict with rtmr0, rtmr1, rtmr2, rtmr3 keys

    Raises:
        RuntimeError: If extraction fails or measurements are invalid
    """
    from guardian_cli.utils import remote_execute, SSHResult

    logger.info("🔬 Extracting TDX measurements from boot image...")

    boot_image = Path(boot_image_path)
    extract_script = Path(extract_script_path)
    workspace = Path(workspace_path)

    # Compute hash on remote to avoid downloading large file
    logger.debug(f"Computing hash of {boot_image}...")
    hash_result = remote_execute(
        config, f"sha256sum {boot_image} | cut -d' ' -f1 | head -c 16", streaming=False, raise_on_nonzero=True
    )
    image_hash = hash_result.stdout.strip()
    logger.info(f"Boot image hash: {image_hash}")

    # Check cache unless forced
    if not force_extract:
        # Try to load from remote cache
        cache_path = get_measurements_cache_path(workspace_path)
        cache_file = cache_path / f"{image_hash}.json"

        cache_result = remote_execute(
            config,
            f"test -f {cache_file} && cat {cache_file} || echo 'NOCACHE'",
            streaming=False,
            raise_on_nonzero=False,
        )
        if cache_result.stdout.strip() != "NOCACHE":
            try:
                measurements = json.loads(cache_result.stdout)
                required_keys = ["rtmr0", "rtmr1", "rtmr2", "rtmr3"]
                if all(key in measurements for key in required_keys):
                    logger.info(f"✅ Using cached measurements for image {image_hash}")
                    return measurements
            except (json.JSONDecodeError, KeyError):
                logger.warning("Cache file corrupted, will re-extract")

    # Extract fresh measurements
    logger.info("Running measurement extraction (this takes ~45 seconds)...")
    measurements_file = workspace / "tdx-measurements.txt"

    extract_task = None
    if progress is not None:
        extract_task = progress.add_task("Extract TDX Measurements", total=None)

    try:
        result = remote_execute(config, f"{extract_script} {measurements_file}", streaming=True, raise_on_nonzero=True)

        # Read the measurements file
        read_result = remote_execute(config, f"cat {measurements_file}", streaming=False, raise_on_nonzero=True)
        # Parse measurements
        measurements = parse_tdx_info_output(read_result.stdout)
        logger.info(f"✅ Extracted measurements: rtmr0={measurements['rtmr0'][:16]}...")

        # Cache for next time
        cache_dir = get_measurements_cache_path(workspace_path)
        remote_execute(config, f"mkdir -p {cache_dir}", streaming=False, raise_on_nonzero=False)

        measurements_json = json.dumps(measurements, indent=2)
        cache_file = cache_dir / f"{image_hash}.json"
        remote_execute(
            config, f"cat > {cache_file} << 'EOF'\n{measurements_json}\nEOF", streaming=False, raise_on_nonzero=False
        )
        logger.info(f"✅ Cached measurements for future runs")

        if progress is not None and extract_task is not None:
            progress.update(extract_task, completed=1, total=1)

        return measurements

    except Exception as e:
        logger.error(f"❌ Measurement extraction failed: {e}")
        logger.error("TDX hardware is required for measurement extraction.")
        logger.error("Make sure you're running on a TDX-capable host with KVM enabled.")
        raise RuntimeError(f"Failed to extract measurements: {e}") from e


def generate_registry_yaml(
    measurements: Dict[str, str],
    bootstrap_ips: list,
    namespace: str = "guardian",
    description: str = "Auto-generated from test VM build",
) -> str:
    """
    Generate registry.yaml content from measurements.

    Args:
        measurements: Dict with rtmr0-3 keys
        bootstrap_ips: List of IP addresses for bootstrap nodes
        namespace: Measurement namespace
        description: Description for measurement entry

    Returns:
        YAML content as string
    """
    registry = {
        "measurements": {
            namespace: [
                {
                    "rtmr0": measurements["rtmr0"],
                    "rtmr1": measurements["rtmr1"],
                    "rtmr2": measurements["rtmr2"],
                    "rtmr3": measurements["rtmr3"],
                    "revoked": False,
                    "description": description,
                }
            ]
        },
        "nodes": {namespace: [{"ip_address": ip, "raft_port": 8444, "api_port": 8443} for ip in bootstrap_ips]},
    }

    # Add header comment
    header = (
        "# Guardian Measurement Registry Configuration\n"
        "# AUTO-GENERATED - DO NOT EDIT MANUALLY\n"
        "#\n"
        f"# Generated from boot image measurements\n"
        f"# Namespace: {namespace}\n"
        "#\n\n"
    )

    yaml_content = yaml.dump(registry, default_flow_style=False, sort_keys=False)
    return header + yaml_content
