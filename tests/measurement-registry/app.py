"""
Guardian Measurement Registry - Trusted TDX Measurement Whitelist

This service provides a REST API for storing and verifying TDX measurements.
It is queried by Guardian nodes during attestation verification to determine
if a node's measurements are trusted for cluster admission.

CRITICAL SECURITY FUNCTION: Only nodes with measurements in this registry
can join the Guardian cluster.
"""

from fastapi import FastAPI, HTTPException, Body
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Dict, List, Optional, Any
from datetime import datetime
import logging

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Guardian Measurement Registry",
    description="Trusted TDX measurement whitelist for cluster admission control",
    version="1.0.0",
)

# CORS for development (TODO: Restrict in production)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory storage (namespace → measurements)
# Production: Replace with persistent database (SQLite, PostgreSQL, etc.)
registry: Dict[str, Dict[str, Any]] = {}


class Measurement(BaseModel):
    """TDX measurement whitelist entry"""

    measurement_hash: str
    description: str
    rtmr_values: Optional[Dict[str, str]] = None
    tcb_status_required: str = "UpToDate"
    added_at: datetime = Field(default_factory=datetime.utcnow)
    valid_until: Optional[datetime] = None
    tags: List[str] = []


class VerifyRequest(BaseModel):
    """Verification request payload"""

    measurement_hash: str
    tcb_status: Optional[str] = "UpToDate"


@app.get("/health")
async def health():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "timestamp": datetime.utcnow().isoformat(),
        "namespaces": list(registry.keys()),
        "total_measurements": sum(len(ns["measurements"]) for ns in registry.values()),
    }


@app.post("/measurements/{namespace}")
async def add_measurement(namespace: str, measurement: Measurement):
    """
    Add measurement to namespace whitelist

    Args:
        namespace: Namespace identifier (e.g., "guardian-cluster")
        measurement: Measurement data including hash, description, RTMR values

    Returns:
        Status and measurement count
    """
    logger.info(f"Adding measurement to namespace '{namespace}': {measurement.measurement_hash[:16]}...")

    if namespace not in registry:
        registry[namespace] = {"name": namespace, "measurements": [], "created_at": datetime.utcnow().isoformat()}

    # Check for duplicates
    existing = registry[namespace]["measurements"]
    if any(m["measurement_hash"] == measurement.measurement_hash for m in existing):
        logger.warning(f"Duplicate measurement rejected: {measurement.measurement_hash[:16]}...")
        raise HTTPException(
            status_code=409,
            detail=f"Measurement {measurement.measurement_hash[:32]}... already exists in namespace '{namespace}'",
        )

    registry[namespace]["measurements"].append(measurement.dict())

    logger.info(f"✅ Measurement added to '{namespace}': {measurement.description}")

    return {
        "status": "added",
        "namespace": namespace,
        "measurement_hash": measurement.measurement_hash,
        "count": len(registry[namespace]["measurements"]),
    }


@app.get("/measurements/{namespace}")
async def get_measurements(namespace: str):
    """
    Get all measurements in namespace

    Args:
        namespace: Namespace identifier

    Returns:
        Namespace data including all measurements
    """
    if namespace not in registry:
        raise HTTPException(status_code=404, detail=f"Namespace '{namespace}' not found")

    return registry[namespace]


@app.post("/measurements/{namespace}/verify")
async def verify_measurement(namespace: str, request: VerifyRequest):
    """
    Verify if measurement is in whitelist

    *** CRITICAL ENDPOINT FOR CLUSTER ADMISSION CONTROL ***

    This endpoint is called by Guardian nodes during attestation verification.
    It determines if a node can join the Raft cluster.

    Args:
        namespace: Namespace to check
        request: Verification request with measurement hash and TCB status

    Returns:
        Verification result with reason
    """
    logger.info(f"Verifying measurement in '{namespace}': {request.measurement_hash[:16]}...")

    if namespace not in registry:
        logger.warning(f"Namespace not found: {namespace}")
        return {
            "verified": False,
            "reason": f"Namespace '{namespace}' not found",
            "measurement_hash": request.measurement_hash,
        }

    measurements = registry[namespace]["measurements"]

    for m in measurements:
        if m["measurement_hash"] == request.measurement_hash:
            # Check expiry
            if m.get("valid_until"):
                expiry = datetime.fromisoformat(m["valid_until"])
                if expiry < datetime.utcnow():
                    logger.warning(f"Measurement expired: {request.measurement_hash[:16]}...")
                    return {
                        "verified": False,
                        "reason": "Measurement expired",
                        "expired_at": m["valid_until"],
                        "measurement_hash": request.measurement_hash,
                    }

            # Check TCB status requirement
            required_tcb = m.get("tcb_status_required", "UpToDate")
            provided_tcb = request.tcb_status

            if not is_tcb_acceptable(provided_tcb, required_tcb):
                logger.warning(f"TCB status mismatch: provided='{provided_tcb}', required='{required_tcb}'")
                return {
                    "verified": False,
                    "reason": f"TCB status '{provided_tcb}' does not meet requirement '{required_tcb}'",
                    "measurement_hash": request.measurement_hash,
                }

            # ✅ APPROVED
            logger.info(f"✅ Measurement APPROVED: {m['description']} ({request.measurement_hash[:16]}...)")
            return {
                "verified": True,
                "measurement": m,
                "measurement_hash": request.measurement_hash,
                "verified_at": datetime.utcnow().isoformat(),
            }

    # ❌ NOT FOUND IN WHITELIST
    logger.warning(f"❌ Measurement REJECTED (not in whitelist): {request.measurement_hash[:16]}...")
    return {"verified": False, "reason": "Measurement not in whitelist", "measurement_hash": request.measurement_hash}


@app.delete("/measurements/{namespace}/{measurement_hash}")
async def delete_measurement(namespace: str, measurement_hash: str):
    """
    Remove measurement from whitelist (for revocation)

    Args:
        namespace: Namespace identifier
        measurement_hash: Hash of measurement to remove

    Returns:
        Deletion status
    """
    if namespace not in registry:
        raise HTTPException(status_code=404, detail=f"Namespace '{namespace}' not found")

    measurements = registry[namespace]["measurements"]
    original_count = len(measurements)

    registry[namespace]["measurements"] = [m for m in measurements if m["measurement_hash"] != measurement_hash]

    new_count = len(registry[namespace]["measurements"])

    if original_count == new_count:
        raise HTTPException(
            status_code=404, detail=f"Measurement {measurement_hash[:32]}... not found in namespace '{namespace}'"
        )

    logger.info(f"Deleted measurement from '{namespace}': {measurement_hash[:16]}...")
    return {"status": "deleted", "measurement_hash": measurement_hash, "remaining": new_count}


@app.delete("/measurements/{namespace}")
async def delete_namespace(namespace: str):
    """
    Delete entire namespace

    Args:
        namespace: Namespace identifier

    Returns:
        Deletion status
    """
    if namespace not in registry:
        raise HTTPException(status_code=404, detail=f"Namespace '{namespace}' not found")

    del registry[namespace]
    logger.info(f"Deleted namespace: {namespace}")
    return {"status": "deleted", "namespace": namespace}


def is_tcb_acceptable(provided: Optional[str], required: str) -> bool:
    """
    Check if provided TCB status meets minimum requirement

    TCB hierarchy (higher is better):
    - UpToDate: Fully patched platform
    - SWHardeningNeeded: Software mitigations needed
    - ConfigurationNeeded: BIOS settings needed
    - ConfigurationAndSWHardeningNeeded: Both needed
    - OutOfDate: Old microcode/enclaves
    - Revoked: Platform compromised

    Args:
        provided: TCB status from attestation quote
        required: Minimum acceptable TCB status

    Returns:
        True if provided meets or exceeds requirement
    """
    if provided is None:
        provided = "Unknown"

    tcb_hierarchy = {
        "UpToDate": 5,
        "SWHardeningNeeded": 4,
        "ConfigurationNeeded": 3,
        "ConfigurationAndSWHardeningNeeded": 2,
        "OutOfDate": 1,
        "Revoked": 0,
        "Unknown": 0,
    }

    provided_level = tcb_hierarchy.get(provided, 0)
    required_level = tcb_hierarchy.get(required, 5)

    return provided_level >= required_level


if __name__ == "__main__":
    import uvicorn

    logger.info("Starting Guardian Measurement Registry...")
    uvicorn.run(app, host="0.0.0.0", port=9000)
