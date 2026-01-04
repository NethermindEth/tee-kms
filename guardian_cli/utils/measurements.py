"""TDX measurement extraction utilities."""

import logging

from guardian_cli.utils import remote_execute

logger = logging.getLogger("guardian.measurements")


def extract_measurements(config: dict, workspace: str, ip_octet: int, progress=None):
    """
    Extract TDX measurements by running the extract script on the TDX host.

    Measurements are cached globally at /tmp/guardian-rtmr-cache/{hash}/measurements.txt.
    The script handles caching - if measurements exist for this boot.img hash, it returns immediately.

    Args:
        config: Guardian config dict
        workspace: Remote workspace path
        ip_octet: IP octet for the extraction VM (e.g., 20 for 192.168.122.20)
        progress: Optional rich Progress instance for UI feedback
    """
    task_id = None
    if progress:
        task_id = progress.add_task("Extract TDX measurements", total=1)

    extract_script = f"{workspace}/test-vm-result/extract-tdx-measurements"
    remote_execute(config, f"{extract_script} --ip-octet {ip_octet}", streaming=True)

    if progress and task_id is not None:
        progress.update(task_id, completed=1)

    logger.info("Measurements extracted and cached")
