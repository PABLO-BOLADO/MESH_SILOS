"""MESH_SILOS backend package — FastAPI REST surface for the Next.js UI."""

__all__ = ["app", "errors", "auth", "state", "jobs"]

from .errors import (  # noqa: F401
    E001_INVALID_URI,
    E002_FILE_NOT_FOUND,
    E003_PAYLOAD_TOO_LARGE,
    E004_UNAUTHORIZED,
    E005_FORBIDDEN,
    E006_INVALID_YAML,
    E007_PROJECT_NOT_FOUND,
    E008_ALREADY_RUNNING,
    E101_CONNECTOR_TIMEOUT,
    E102_PROFILE_FAILED,
    E103_WORKER_CRASHED,
    E104_NO_MESH_SILOS,
    E201_PAYROLL_DETECTED,
    E202_AUDIT_TAMPERED,
    E203_AIRGAP_VIOLATION,
    MeshSilosError,
    http_status_for,
    make_error,
)
