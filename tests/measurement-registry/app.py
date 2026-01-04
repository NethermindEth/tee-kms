"""
Guardian Measurement Registry - HTTP Implementation

Provides two core functions:
1. Measurement Verification - validate TDX measurements against trusted list
2. Node Discovery - provide bootstrap IPs for cluster formation

Spec: docs/measurement_registry.md
"""

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import List, Dict, Optional
from pathlib import Path
import yaml
import logging
from hashlib import sha256
import threading
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Guardian Measurement Registry",
    description="Trusted TDX measurement verification and node discovery",
    version="1.0.0",
)


# --- Data Models (matching spec) ---


class TrustedMeasurement(BaseModel):
    """Trusted measurement entry from registry"""

    namespace: str
    rtmr0: str  # 48 bytes hex (96 chars)
    rtmr1: str
    rtmr2: str
    rtmr3: str
    revoked: bool


class BootstrapNode(BaseModel):
    """Bootstrap node endpoint"""

    ip_address: str
    raft_port: int
    api_port: int


class NodesResponse(BaseModel):
    """Response for GET /nodes"""

    nodes: List[BootstrapNode]


class MeasurementEntry(BaseModel):
    """Measurement entry for POST /config"""

    rtmr0: str
    rtmr1: str
    rtmr2: str
    rtmr3: str
    revoked: bool = False
    description: str = ""


class NamespaceConfig(BaseModel):
    """Configuration for a namespace via POST /config"""

    namespace: str
    measurements: List[MeasurementEntry]
    nodes: List[BootstrapNode]


# --- In-Memory Storage ---

# Loaded from registry.yaml at boot
# Structure: {namespace: {measurement_hash: TrustedMeasurement}}
measurements: Dict[str, Dict[str, TrustedMeasurement]] = {}

# Structure: {namespace: [BootstrapNode]}
bootstrap_nodes: Dict[str, List[BootstrapNode]] = {}

# Thread lock for safe reloading
registry_lock = threading.Lock()


# --- Helper Functions ---


def compute_measurement_hash(rtmr0: str, rtmr1: str, rtmr2: str, rtmr3: str) -> str:
    """
    Compute measurement hash from RTMRs

    measurement_hash = SHA-256(RTMR0 || RTMR1 || RTMR2 || RTMR3)

    Returns: 32 byte hash as hex string (64 chars)
    """
    rtmr0_bytes = bytes.fromhex(rtmr0)
    rtmr1_bytes = bytes.fromhex(rtmr1)
    rtmr2_bytes = bytes.fromhex(rtmr2)
    rtmr3_bytes = bytes.fromhex(rtmr3)

    hasher = sha256()
    hasher.update(rtmr0_bytes)
    hasher.update(rtmr1_bytes)
    hasher.update(rtmr2_bytes)
    hasher.update(rtmr3_bytes)

    return hasher.hexdigest()


def load_registry(config_path: str = "/app/registry.yaml"):
    """Load measurements and nodes from YAML config file (thread-safe)"""

    path = Path(config_path)
    if not path.exists():
        logger.warning(f"Registry config not found at {config_path}, starting with empty registry")
        return

    logger.info(f"Loading registry from {config_path}")

    try:
        with open(path) as f:
            config = yaml.safe_load(f)

        # Build new data structures
        new_measurements: Dict[str, Dict[str, TrustedMeasurement]] = {}
        new_bootstrap_nodes: Dict[str, List[BootstrapNode]] = {}

        # Load measurements
        if "measurements" in config:
            for namespace, entries in config["measurements"].items():
                if namespace not in new_measurements:
                    new_measurements[namespace] = {}

                for entry in entries:
                    measurement_hash = compute_measurement_hash(
                        entry["rtmr0"], entry["rtmr1"], entry["rtmr2"], entry["rtmr3"]
                    )

                    trusted = TrustedMeasurement(
                        namespace=namespace,
                        rtmr0=entry["rtmr0"],
                        rtmr1=entry["rtmr1"],
                        rtmr2=entry["rtmr2"],
                        rtmr3=entry["rtmr3"],
                        revoked=entry.get("revoked", False),
                    )

                    new_measurements[namespace][measurement_hash] = trusted

                    revoked_str = "REVOKED" if trusted.revoked else "trusted"
                    desc = entry.get("description", "")
                    logger.info(f"  [{namespace}] {measurement_hash[:16]}... ({revoked_str}) - {desc}")

        # Load bootstrap nodes
        if "nodes" in config:
            for namespace, node_list in config["nodes"].items():
                new_bootstrap_nodes[namespace] = [BootstrapNode(**node) for node in node_list]
                logger.info(f"  [{namespace}] Loaded {len(new_bootstrap_nodes[namespace])} bootstrap nodes")

        # Atomically swap the global state with lock
        with registry_lock:
            measurements.clear()
            measurements.update(new_measurements)
            bootstrap_nodes.clear()
            bootstrap_nodes.update(new_bootstrap_nodes)

        logger.info(
            f"Registry loaded: {sum(len(ns) for ns in measurements.values())} measurements, "
            f"{sum(len(ns) for ns in bootstrap_nodes.values())} nodes"
        )

    except Exception as e:
        logger.error(f"Failed to load registry: {e}")
        raise


# --- File Watcher for Hot Reload ---


class RegistryReloadHandler(FileSystemEventHandler):
    """Watches registry.yaml and triggers reload on modifications"""

    def __init__(self, config_path: str):
        self.config_path = config_path
        super().__init__()

    def on_modified(self, event):
        if event.src_path == self.config_path:
            logger.info(f"Registry file changed: {event.src_path}, reloading...")
            try:
                load_registry(self.config_path)
                logger.info("Registry reload complete")
            except Exception as e:
                logger.error(f"Failed to reload registry: {e}")


# Global observer instance
registry_observer = None


# --- API Endpoints (matching spec) ---


@app.get("/health")
async def health():
    """Health check"""
    with registry_lock:
        return {
            "status": "healthy",
            "namespaces": list(measurements.keys()),
            "total_measurements": sum(len(ns) for ns in measurements.values()),
            "total_nodes": sum(len(ns) for ns in bootstrap_nodes.values()),
        }


@app.get("/measurements/{namespace}/{measurement_hash}")
async def get_measurement(namespace: str, measurement_hash: str):
    """
    Get trusted measurement (spec endpoint)

    GET /measurements/{namespace}/{measurement_hash}

    Returns:
      200: Measurement found
      404: Measurement not found
    """
    with registry_lock:
        if namespace not in measurements:
            raise HTTPException(status_code=404, detail="Namespace not found")

        measurement = measurements[namespace].get(measurement_hash)
        if not measurement:
            raise HTTPException(status_code=404, detail="Measurement not found")

        # Return format matching spec
        return {
            "namespace": measurement.namespace,
            "rtmr0": measurement.rtmr0,
            "rtmr1": measurement.rtmr1,
            "rtmr2": measurement.rtmr2,
            "rtmr3": measurement.rtmr3,
            "revoked": measurement.revoked,
        }


@app.get("/nodes", response_model=NodesResponse)
async def get_nodes(namespace: Optional[str] = "guardian"):
    """
    Get bootstrap nodes for namespace (spec endpoint)

    GET /nodes?namespace=guardian

    Returns list of bootstrap IPs for initial cluster discovery
    """
    with registry_lock:
        if namespace not in bootstrap_nodes:
            # Return empty list instead of 404 (allows new clusters)
            logger.warning(f"No bootstrap nodes found for namespace '{namespace}'")
            return NodesResponse(nodes=[])

        return NodesResponse(nodes=bootstrap_nodes[namespace])


# --- Dynamic Configuration API (for test automation) ---


@app.post("/config")
async def configure_namespace(config: NamespaceConfig):
    """
    Configure measurements and nodes for a namespace.

    Called by test automation before launching VMs. Replaces any
    existing configuration for the namespace.

    POST /config
    {
        "namespace": "guardian",
        "measurements": [{"rtmr0": "...", "rtmr1": "...", "rtmr2": "...", "rtmr3": "..."}],
        "nodes": [{"ip_address": "192.168.122.20", "raft_port": 8444, "api_port": 8443}]
    }
    """
    namespace = config.namespace

    with registry_lock:
        # Clear existing namespace data
        measurements.pop(namespace, None)
        bootstrap_nodes.pop(namespace, None)

        # Add measurements
        if config.measurements:
            measurements[namespace] = {}
            for entry in config.measurements:
                measurement_hash = compute_measurement_hash(entry.rtmr0, entry.rtmr1, entry.rtmr2, entry.rtmr3)
                trusted = TrustedMeasurement(
                    namespace=namespace,
                    rtmr0=entry.rtmr0,
                    rtmr1=entry.rtmr1,
                    rtmr2=entry.rtmr2,
                    rtmr3=entry.rtmr3,
                    revoked=entry.revoked,
                )
                measurements[namespace][measurement_hash] = trusted

        # Add bootstrap nodes
        if config.nodes:
            bootstrap_nodes[namespace] = list(config.nodes)

    logger.info(
        f"Configured namespace '{namespace}': {len(config.measurements)} measurements, {len(config.nodes)} nodes"
    )

    return {
        "status": "configured",
        "namespace": namespace,
        "measurements": len(config.measurements),
        "nodes": len(config.nodes),
    }


@app.delete("/config")
async def clear_all_config():
    """
    Clear all measurements and nodes.

    Called by test cleanup to reset registry state.

    DELETE /config
    """
    with registry_lock:
        measurement_count = sum(len(ns) for ns in measurements.values())
        node_count = sum(len(ns) for ns in bootstrap_nodes.values())

        measurements.clear()
        bootstrap_nodes.clear()

    logger.info(f"Cleared all config: {measurement_count} measurements, {node_count} nodes")

    return {
        "status": "cleared",
        "measurements_removed": measurement_count,
        "nodes_removed": node_count,
    }


@app.delete("/config/{namespace}")
async def clear_namespace(namespace: str):
    """
    Clear measurements and nodes for a specific namespace.

    DELETE /config/{namespace}
    """
    with registry_lock:
        measurement_count = len(measurements.get(namespace, {}))
        node_count = len(bootstrap_nodes.get(namespace, []))

        measurements.pop(namespace, None)
        bootstrap_nodes.pop(namespace, None)

    logger.info(f"Cleared namespace '{namespace}': {measurement_count} measurements, {node_count} nodes")

    return {
        "status": "cleared",
        "namespace": namespace,
        "measurements_removed": measurement_count,
        "nodes_removed": node_count,
    }


# --- Startup & Shutdown ---


@app.on_event("startup")
async def startup_event():
    """Load registry on startup and start file watcher"""
    global registry_observer

    config_path = "/app/registry.yaml"

    # Load initial registry
    load_registry(config_path)

    # Start file watcher for hot-reload
    registry_observer = Observer()
    event_handler = RegistryReloadHandler(config_path)
    registry_observer.schedule(event_handler, path="/app", recursive=False)
    registry_observer.start()
    logger.info("Registry file watcher started - hot-reload enabled")


@app.on_event("shutdown")
async def shutdown_event():
    """Stop file watcher on shutdown"""
    global registry_observer

    if registry_observer:
        registry_observer.stop()
        registry_observer.join(timeout=5)
        logger.info("Registry file watcher stopped")


if __name__ == "__main__":
    import uvicorn

    logger.info("Starting Guardian Measurement Registry...")
    uvicorn.run(app, host="0.0.0.0", port=9000)
