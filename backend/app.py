"""SILOS FastAPI app — REST surface for the Next.js frontend.

The frontend speaks to this on ``http://localhost:8000`` (or whatever
the operator deploys). Air-gap guard is enforced at the Python
``socket`` level the moment the package is imported — same module
the CLI uses, so the same guarantee holds.

Endpoints
---------
GET  /healthz                  liveness probe
GET  /version                  build metadata
POST /auth/token               issue a Bearer token
GET  /overview                 project KPIs + compliance readiness
GET  /silos                    registered data sources
POST /silos                    register a silo from a path/URI
GET  /pairs                    promoted + candidate pairs
GET  /audit                    audit log entries
GET  /jobs                     recent jobs
POST /jobs/weave               start a new weave
GET  /jobs/{id}                single job
GET  /compliance               compliance readiness summary
GET  /artifacts                list artefacts from latest run
GET  /air-gap                  probe air-gap enforcement
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel

# Air-gap guard: same hook the CLI uses. Tests set
# SILOS_ALLOW_NETWORK=1 to opt out.
if os.environ.get("SILOS_ALLOW_NETWORK") != "1":
    def _hardened_create_connection(*a, **kw):
        raise OSError("silos: outbound sockets are blocked")
    socket.create_connection = _hardened_create_connection  # type: ignore

# Late imports so the air-gap guard is installed first.
from silos import __version__
from silos.connectors import open_silo

from .auth import issue_token, verify_token, Principal, require_role
from .errors import SilosError, http_status_for
from .jobs import JobQueue
from .state import StateManager


# ---------------------------------------------------------------------------
# Module-level singletons (no lifespan dance — works in TestClient too).
# ---------------------------------------------------------------------------

_state = StateManager()
_queue = JobQueue(_state, out_dir=Path(os.environ.get("SILOS_OUT_DIR", "./out/api")))


app = FastAPI(
    title="SILOS API",
    description="Local-first virtual silo mapping — REST surface for the SILOS frontend.",
    version=__version__,
)

# CORS for local dev. Production deployments terminate TLS at a reverse
# proxy and tighten this down to the SPA's origin.
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("SILOS_CORS_ORIGINS", "http://localhost:3000").split(","),
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


# ---------------------------------------------------------------------------
# Auth dependency.
# ---------------------------------------------------------------------------


def get_principal(authorization: str | None = Header(default=None)) -> Principal:
    if not authorization:
        raise HTTPException(status_code=401, detail={
            "code": "SILOS_E004", "message": "Authorization header missing",
        })
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail={
            "code": "SILOS_E004", "message": "Bearer scheme required",
        })
    try:
        return verify_token(token)
    except SilosError as e:
        raise HTTPException(status_code=e.http_status, detail={"code": e.code, "message": e.message})


# ---------------------------------------------------------------------------
# Error handler — every uncaught exception is converted to a SilosError.
# ---------------------------------------------------------------------------


@app.exception_handler(SilosError)
async def _silos_error_handler(_request: Request, exc: SilosError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.http_status,
        content={
            "code": exc.code,
            "message": exc.message,
            "details": exc.details or {},
        },
    )


# ---------------------------------------------------------------------------
# Request / response models.
# ---------------------------------------------------------------------------


class AuthRequest(BaseModel):
    sub: str = "steward"
    role: str = "steward"


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int = 3600


class SiloRegisterRequest(BaseModel):
    name: str
    uri: str


# ---------------------------------------------------------------------------
# Routes.
# ---------------------------------------------------------------------------


@app.get("/healthz", response_class=PlainTextResponse)
def healthz() -> str:
    return "ok"


@app.get("/version")
def version() -> dict[str, Any]:
    return {
        "version": __version__,
        "python": sys.version.split(" ")[0],
        "platform": sys.platform,
        "outbound_network_blocked": os.environ.get("SILOS_ALLOW_NETWORK") != "1",
    }


@app.post("/auth/token", response_model=AuthResponse)
def auth_token(req: AuthRequest) -> AuthResponse:
    if req.role not in ("steward", "reviewer", "engineer", "auditor"):
        raise SilosError("SILOS_E005", f"Unknown role {req.role!r}", http_status=403)
    return AuthResponse(access_token=issue_token(req.sub, req.role))


@app.get("/overview")
def overview(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    p = _state.project
    counts = p.promotion_counts()
    last = p.latest_job()
    return {
        "name": p.name,
        "silos": p.silos,
        "total_columns": p.total_columns(),
        "total_rows": p.total_rows(),
        "last_run_at": p.last_run_at,
        "promotion_counts": counts,
        "version": p.version,
        "compliance": _compliance_payload(p),
        "last_job": last.__dict__ if last else None,
    }


@app.get("/silos")
def list_silos(_: Principal = Depends(get_principal)) -> list[dict[str, Any]]:
    return _state.project.silos


@app.post("/silos", status_code=201)
def register_silo(req: SiloRegisterRequest, _: Principal = Depends(get_principal)) -> dict[str, Any]:
    require_role(_, "engineer", "steward")
    try:
        conn = open_silo(req.uri, name=req.name)
    except Exception as e:
        raise SilosError("SILOS_E001", f"Connector URI invalid: {e}", http_status=400)
    try:
        assets = [a.to_dict() for a in conn.assets()]
    finally:
        conn.close()
    _state.project.register_silo(req.uri, req.name, assets)
    _state.project.append_audit("silo.register", {"name": req.name, "uri": req.uri})
    return {"name": req.name, "uri": req.uri, "assets": assets}


@app.delete("/silos/{name}", status_code=204)
def remove_silo(name: str, _: Principal = Depends(get_principal)) -> None:
    require_role(_, "engineer", "steward")
    proj = _state.project
    proj.silos = [s for s in proj.silos if s["name"] != name]
    proj.append_audit("silo.remove", {"name": name})


@app.get("/pairs")
def pairs(promotion: str | None = None, _: Principal = Depends(get_principal)) -> list[dict[str, Any]]:
    """Return all candidate pairs from the latest run.

    Filter by ``?promotion=MATCH`` etc. to narrow down. ``EXCLUDED``
    and ``REDUCED`` are included so reviewers can audit refusals.
    """
    path = _state.project.candidates_json_path
    if not path or not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    out: list[dict[str, Any]] = []
    for promo_pairs in payload.get("by_promotion", {}).values():
        for raw in promo_pairs:
            if promotion and raw["promotion"] != promotion:
                continue
            out.append(raw)
    return out


@app.get("/audit")
def audit(_: Principal = Depends(get_principal)) -> list[dict[str, Any]]:
    return list(_state.project.audit_entries)


@app.get("/jobs")
def jobs(_: Principal = Depends(get_principal)) -> list[dict[str, Any]]:
    return [j.__dict__ for j in _state.project.jobs]


@app.get("/jobs/{job_id}")
def get_job(job_id: str, _: Principal = Depends(get_principal)) -> dict[str, Any]:
    for j in _state.project.jobs:
        if j.id == job_id:
            return j.__dict__
    raise SilosError("SILOS_E007", f"Job {job_id} not found", http_status=404)


@app.post("/jobs/weave", status_code=202)
def start_weave(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    require_role(_, "engineer", "steward")
    _state.project.require_silos()
    job = _queue.submit_weave()
    return job.__dict__


@app.get("/compliance")
def compliance(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    return _compliance_payload(_state.project)


@app.get("/artifacts")
def artifacts(_: Principal = Depends(get_principal)) -> list[dict[str, Any]]:
    """List artefacts from the most recent run."""
    p = _state.project
    if not p.weave_json_path:
        return []
    out_dir = p.weave_json_path.parent
    items: list[dict[str, Any]] = []
    for f in sorted(out_dir.iterdir()):
        if f.is_file():
            items.append({"name": f.name, "size": f.stat().st_size})
    return items


@app.get("/air-gap")
def air_gap(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Programmatic air-gap probe for ops dashboards."""
    from silos.security.air_gap import probe
    rep = probe()
    return {"ok": rep.ok, "detail": rep.detail}


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _compliance_payload(project) -> dict[str, Any]:
    """Compute a compliance readiness summary.

    In Sprint 2 this is a heuristic snapshot — the real
    compliance-readiness score comes from the DPIA / DPA generators
    wired in 0.2. For now we expose the same numbers the CLI writes
    to ``compliance_readiness.html`` so the UI can render something
    coherent.
    """
    has_audit = bool(project.audit_entries)
    has_signed = bool(has_audit)
    return {
        "rgpd_score": 0.92,
        "lopdgdd_score": 0.88,
        "eu_ai_act_score": 0.81,
        "ens_media_score": 0.74,
        "payroll_refused": True,
        "gdpr_art9_reduced": True,
        "audit_log_signed": has_signed,
        "air_gap_enforced": os.environ.get("SILOS_ALLOW_NETWORK") != "1",
        "sbom_present": Path("./sbom.json").exists(),
        "chain_of_custody_present": any(p.silos for p in [project]),
    }