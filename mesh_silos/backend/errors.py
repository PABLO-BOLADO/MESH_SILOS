"""Stable error codes for MESH_SILOS.

Error codes are emitted by both the CLI (``mesh_silos verify``) and the
FastAPI backend. They are the contract operators grep production
logs against; *do not rename* without a deprecation cycle.

Format: ``MESH_E0NN`` — three-digit, monotonically increasing per
release. Sprint 0.1 reserves E001..E099 for argument/IO problems;
E1xx for orchestrator problems; E2xx for compliance problems.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MeshSilosError(Exception):
    code: str
    message: str
    http_status: int = 400
    details: dict[str, Any] | None = None

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"

    def to_payload(self) -> dict[str, Any]:
        """Serialise to the JSON envelope returned by the FastAPI handler.

        The handler in ``app.py`` calls this when it catches a
        :class:`MeshSilosError` so the response body shape is stable
        regardless of which middleware generated the error.
        """
        out: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "http_status": self.http_status,
        }
        if self.details:
            out["details"] = self.details
        return out


# ---------------------------------------------------------------------------
# Catalogue — extend, never reorder.
# ---------------------------------------------------------------------------

E001_INVALID_URI = "MESH_E001"  # Connector URI scheme unknown.
E002_FILE_NOT_FOUND = "MESH_E002"  # Silo file does not exist.
E003_PAYLOAD_TOO_LARGE = "MESH_E003"  # A request body exceeded our cap.
E004_UNAUTHORIZED = "MESH_E004"  # Missing / invalid auth token.
E005_FORBIDDEN = "MESH_E005"  # Role insufficient.
E006_INVALID_YAML = "MESH_E006"  # Knowledge Framework YAML invalid.
E007_PROJECT_NOT_FOUND = "MESH_E007"  # No project in cwd.
E008_ALREADY_RUNNING = "MESH_E008"  # A weave is already in progress.
# NOTE: E009 is taken by the request-size middleware in ``app.py``
# ("request body exceeds cap"), so the next free slot is E010.
E010_RATE_LIMITED = "MESH_E010"  # Rate limit exceeded (HTTP 429).
# A query parameter was rejected rather than silently ignored. Endpoints used
# to take an unrecognised value and answer with something plausible, which is
# how the audit screen came to page the wrong end of its log.
E011_INVALID_PARAMETER = "MESH_E011"  # A query parameter is out of contract.

E101_CONNECTOR_TIMEOUT = "MESH_E101"  # Connector timed out.
E102_PROFILE_FAILED = "MESH_E102"  # Profiler raised.
E103_WORKER_CRASHED = "MESH_E103"  # A worker raised.
E104_NO_MESH_SILOS = "MESH_E104"  # 0 silos registered.

E201_PAYROLL_DETECTED = "MESH_E201"  # Payroll column in --strict mode.
E202_AUDIT_TAMPERED = "MESH_E202"  # Hash chain mismatch.
E203_AIRGAP_VIOLATION = "MESH_E203"  # An outbound socket was created.


def make_error(code: str, message: str, http_status: int = 400, **details: Any) -> MeshSilosError:
    return MeshSilosError(code=code, message=message, http_status=http_status, details=dict(details) or None)


def http_status_for(code: str) -> int:
    """Map a MESH_E0NN code to an HTTP status code."""
    if code in (E004_UNAUTHORIZED,):
        return 401
    if code in (E005_FORBIDDEN,):
        return 403
    if code in (E002_FILE_NOT_FOUND, E007_PROJECT_NOT_FOUND, E104_NO_MESH_SILOS):
        return 404
    if code in (E008_ALREADY_RUNNING,):
        return 409
    if code in (E010_RATE_LIMITED,):
        return 429
    if code in (E101_CONNECTOR_TIMEOUT, E202_AUDIT_TAMPERED, E203_AIRGAP_VIOLATION, E201_PAYROLL_DETECTED):
        return 422
    return 400
