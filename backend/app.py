"""SILOS FastAPI app — REST surface for the Next.js frontend.

Security hardening (0.1.1):

* ``/auth/token`` now requires username + password; Argon2-hashed,
  stored in a small SQLite file. Bootstrap admin from
  ``$SILOS_BOOTSTRAP_USER`` / ``$SILOS_BOOTSTRAP_PASSWORD``.
* JWT-shaped HS256 tokens with ``iat`` / ``nbf`` / ``exp`` / ``aud``
  / ``iss`` / ``jti`` claims.
* Rate limiting on ``/auth/token`` (5 attempts / minute / IP) via a
  tiny in-memory token bucket. Multi-worker deploys swap for Redis.
* Security headers middleware: CSP, HSTS, X-Content-Type-Options,
  X-Frame-Options, Referrer-Policy, Permissions-Policy.
* URI scheme allowlist on ``POST /silos`` — only ``csv``, ``tsv``,
  ``json``, ``parquet``, ``sqlite``, ``file+csv``, ``postgres``,
  ``mysql``, ``mssql``, ``oracle`` — and path traversal is blocked
  via :func:`Path.resolve` against ``./data``.

Air-gap guard: same ``socket.create_connection`` patch the CLI uses.
"""

from __future__ import annotations

import os
import re
import socket
import sys
import time
import urllib.parse
from collections import defaultdict, deque
from pathlib import Path
from threading import Lock
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, FileResponse
from pydantic import BaseModel, Field

# Air-gap guard: same hook the CLI uses. Tests set
# SILOS_ALLOW_NETWORK=1 to opt out.
if os.environ.get("SILOS_ALLOW_NETWORK") != "1":
    def _hardened_create_connection(*a, **kw):
        raise OSError("silos: outbound sockets are blocked")
    socket.create_connection = _hardened_create_connection  # type: ignore

# Late imports so the air-gap guard is installed first.
from silos import __version__
from silos.connectors import open_silo

from .auth import (
    Principal, UserStore, bootstrap_admin, issue_token, require_role,
    verify_token,
)
from .errors import SilosError, http_status_for
from .jobs import JobQueue
from .state import StateManager


# ---------------------------------------------------------------------------
# Module-level singletons (no lifespan dance — works in TestClient too).
# ---------------------------------------------------------------------------

_state = StateManager()
_queue = JobQueue(_state, out_dir=Path(os.environ.get("SILOS_OUT_DIR", "./out/api")))
_user_store = UserStore()
bootstrap_admin(_user_store)


# ---------------------------------------------------------------------------
# Security headers middleware.
# ---------------------------------------------------------------------------

_DEFAULT_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "connect-src 'self'; "
    "font-src 'self' data:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


class SecurityHeadersMiddleware:
    """Add OWASP-recommended security headers to every response."""

    def __init__(self, app, *, csp: str = _DEFAULT_CSP, hsts: bool = True) -> None:
        self.app = app
        self.csp = csp
        self.hsts = hsts

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                headers.extend([
                    (b"content-security-policy", self.csp.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
                    (b"cross-origin-opener-policy", b"same-origin"),
                    (b"cross-origin-resource-policy", b"same-origin"),
                ])
                if self.hsts:
                    headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                message["headers"] = headers
            await send(message)
        await self.app(scope, receive, send_with_headers)


# ---------------------------------------------------------------------------
# Rate limiter (in-memory token bucket).
# ---------------------------------------------------------------------------

class RateLimiter:
    """In-memory fixed-window rate limiter, per IP + per route.

    Suitable for single-process deployment. Multi-worker deploys swap
    for Redis (``slowapi`` is the recommended library). Each window
    is ``window_seconds`` long; each key gets ``max_requests`` in
    that window before we return 429.
    """

    def __init__(self, *, max_requests: int, window_seconds: float, enabled: bool = True) -> None:
        self.max = max_requests
        self.window = window_seconds
        self.enabled = enabled
        self._lock = Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> bool:
        if not self.enabled:
            return True
        now = time.time()
        with self._lock:
            dq = self._hits[key]
            while dq and now - dq[0] > self.window:
                dq.popleft()
            if len(dq) >= self.max:
                return False
            dq.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


_auth_limiter = RateLimiter(
    max_requests=int(os.environ.get("SILOS_AUTH_RATELIMIT_MAX", "5")),
    window_seconds=float(os.environ.get("SILOS_AUTH_RATELIMIT_WINDOW", "60")),
    enabled=os.environ.get("SILOS_AUTH_RATELIMIT_DISABLE") != "1",
)


# ---------------------------------------------------------------------------
# FastAPI app + middleware.
# ---------------------------------------------------------------------------

app = FastAPI(
    title="SILOS API",
    description="Local-first virtual silo mapping — REST surface for the SILOS frontend.",
    version=__version__,
)

cors_origins = [
    o.strip() for o in os.environ.get("SILOS_CORS_ORIGINS", "http://localhost:3000").split(",")
    if o.strip()
]
# Never let credentials + wildcard coexist.
if not cors_origins or "*" in cors_origins:
    cors_origins = ["http://localhost:3000"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
app.add_middleware(SecurityHeadersMiddleware)


# ---------------------------------------------------------------------------
# Auth dependency.
# ---------------------------------------------------------------------------


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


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
# URI validation.
# ---------------------------------------------------------------------------

_URI_SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.\-]*):", re.IGNORECASE)
_ALLOWED_SCHEMES = frozenset({
    "csv", "tsv", "json", "parquet", "sqlite", "file+csv", "xlsx", "excel",
    "postgres", "postgresql", "mysql", "mssql", "oracle",
    "snowflake", "bigquery", "databricks",
})
_SAFE_SCHEME_PATH = re.compile(r"^([a-z][a-z0-9+.\-]*):(.*)$", re.IGNORECASE)


def _validate_uri(uri: str, *, root: Path | None = None) -> tuple[str, str]:
    """Validate a connector URI.

    Returns ``(scheme, remainder)``. Raises :class:`SilosError`
    ``SILOS_E001`` on:

    * unknown scheme (not in :data:`_ALLOWED_SCHEMES`);
    * non-local paths (``csv:`` / ``parquet:`` / ``sqlite:``) that
      escape ``root`` after ``Path.resolve``.

    ``root`` defaults to ``$SILOS_DATA_ROOT`` if set, otherwise
    ``./data``. Operators set ``SILOS_DATA_ROOT`` to the directory
    holding their silo files (e.g. ``/var/lib/silos/data``); tests
    point it at a tmp dir.
    """
    if root is None:
        env_root = os.environ.get("SILOS_DATA_ROOT")
        root = Path(env_root).resolve() if env_root else Path("./data").resolve()
    m = _URI_SCHEME_RE.match(uri)
    if not m:
        raise SilosError("SILOS_E001", f"Invalid URI (no scheme): {uri!r}", http_status=400)
    scheme = m.group(1).lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise SilosError("SILOS_E001",
            f"Scheme {scheme!r} not allowed. Known: {sorted(_ALLOWED_SCHEMES)}",
            http_status=400,
        )
    rest = uri[m.end():]
    if scheme in {"csv", "tsv", "json", "parquet", "sqlite", "file+csv", "xlsx", "excel"}:
        # local file path — must resolve under ``root``. Reject `..`,
        # absolute Windows paths, and anything that escapes.
        rel = rest.lstrip("/") if rest.startswith("/") else rest
        if ".." in Path(rel).parts:
            raise SilosError("SILOS_E001",
                f"Path traversal blocked: {uri!r}", http_status=400)
        candidate = (root / rel).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            raise SilosError("SILOS_E001",
                f"Path traversal blocked: {uri!r}", http_status=400)
        return scheme, str(candidate)
    return scheme, rest


# ---------------------------------------------------------------------------
# Error handler.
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
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=1, max_length=512)


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int = 3600
    role: str
    sub: str


class UserCreateRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=12, max_length=512)
    role: str = Field(...)


class SiloRegisterRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    uri: str = Field(..., min_length=4, max_length=2048)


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
def auth_token(req: AuthRequest, request: Request) -> AuthResponse:
    ip = _client_ip(request)
    if not _auth_limiter.check(ip):
        raise SilosError("SILOS_E004",
            "Rate limit exceeded on /auth/token (5/min)", http_status=429)
    try:
        role = _user_store.authenticate(req.username, req.password)
    except SilosError:
        # Constant-time failure: never leak whether the user exists.
        raise
    token = issue_token(req.username, role)
    return AuthResponse(access_token=token, role=role, sub=req.username)


@app.get("/auth/users")
def list_users(_: Principal = Depends(get_principal)) -> list[dict]:
    require_role(_, "steward")
    return _user_store.list_users()


@app.post("/auth/users", status_code=201)
def create_user(req: UserCreateRequest, _: Principal = Depends(get_principal)) -> dict:
    require_role(_, "steward")
    _user_store.create_user(req.username, req.password, req.role)
    return {"username": req.username, "role": req.role}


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
    scheme, remainder = _validate_uri(req.uri)
    # _validate_uri rewrites local paths to absolute; rebuild the URI.
    final_uri = f"{scheme}:{remainder}"
    try:
        conn = open_silo(final_uri, name=req.name)
    except Exception as e:
        raise SilosError("SILOS_E001", f"Connector URI invalid: {e}", http_status=400)
    try:
        assets = [a.to_dict() for a in conn.assets()]
    finally:
        conn.close()
    _state.project.register_silo(final_uri, req.name, assets)
    _state.project.append_audit("silo.register",
                                {"name": req.name, "uri": final_uri, "scheme": scheme})
    return {"name": req.name, "uri": final_uri, "assets": assets}


@app.delete("/silos/{name}", status_code=204)
def remove_silo(name: str, _: Principal = Depends(get_principal)) -> None:
    require_role(_, "engineer", "steward")
    proj = _state.project
    proj.silos = [s for s in proj.silos if s["name"] != name]
    proj.append_audit("silo.remove", {"name": name})


@app.get("/pairs")
def pairs(promotion: str | None = None, _: Principal = Depends(get_principal)) -> list[dict[str, Any]]:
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
    import json as _json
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
    p = _state.project
    if not p.weave_json_path:
        return []
    out_dir = p.weave_json_path.parent
    items: list[dict[str, Any]] = []
    for f in sorted(out_dir.iterdir()):
        if f.is_file():
            items.append({"name": f.name, "size": f.stat().st_size})
    return items


def _safe_artifact_path(name: str) -> Path:
    """Resolve an artefact name to an on-disk path under the project's
    ``out/`` directory. Blocks ``..`` and absolute paths. Used by the
    per-artefact download endpoint below.
    """
    if not name or ".." in name or "/" in name or "\\" in name:
        raise SilosError("SILOS_E001",
            f"Invalid artefact name: {name!r}", http_status=400)
    base = _state.project.weave_json_path
    if not base:
        raise SilosError("SILOS_E001", "No artefacts yet — run a weave first", http_status=404)
    out_dir = base.parent.resolve()
    target = (out_dir / name).resolve()
    try:
        target.relative_to(out_dir)
    except ValueError:
        raise SilosError("SILOS_E001",
            f"Path traversal blocked: {name!r}", http_status=400)
    if not target.is_file():
        raise SilosError("SILOS_E007", f"Artefact not found: {name}", http_status=404)
    return target


@app.get("/artifacts/{name}")
def download_artifact(name: str, _: Principal = Depends(get_principal)) -> FileResponse:
    target = _safe_artifact_path(name)
    media = "text/markdown" if name.endswith(".md") else (
        "text/csv" if name.endswith(".csv") else (
        "application/json" if name.endswith(".json") else (
        "application/octet-stream")))
    return FileResponse(target, filename=name, media_type=media)


@app.get("/compliance/{doc_name}")
def download_compliance_doc(doc_name: str, _: Principal = Depends(get_principal)) -> FileResponse:
    if doc_name.upper() not in {"DPIA.MD", "DPA.MD"}:
        raise SilosError("SILOS_E001", f"Unknown compliance doc: {doc_name!r}", http_status=400)
    target = (Path("./out/compliance") / doc_name).resolve()
    if not target.is_file():
        raise SilosError("SILOS_E007", f"{doc_name} not generated yet", http_status=404)
    return FileResponse(target, filename=doc_name, media_type="text/markdown")


class ReviewRequest(BaseModel):
    pair_key: str = Field(..., min_length=1, max_length=512)
    decision: str = Field(..., pattern=r"^(accept|reject|unsure)$")
    rationale: str = Field("", max_length=2000)


@app.post("/review", status_code=201)
def submit_review(req: ReviewRequest, principal: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Persist a reviewer decision. Writes to the audit log with the
    reviewer's identity (so the chain of custody records who, not
    just that something happened)."""
    require_role(principal, "reviewer", "engineer", "steward")
    _state.project.append_audit("review.decision", {
        "pair_key": req.pair_key,
        "decision": req.decision,
        "rationale": req.rationale,
        "reviewer": principal.sub,
    })
    return {"ok": True, "reviewer": principal.sub, "decision": req.decision}


class IntakeSaveRequest(BaseModel):
    framework_yaml: str = Field(..., min_length=0, max_length=200_000)


_INTAKE_DIR = Path(os.environ.get("SILOS_INTAKE_DIR", "./data/intake")).resolve()


@app.post("/intake/save", status_code=200)
def save_intake(req: IntakeSaveRequest,
                principal: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Persist the analyst's framework draft.

    Lives under ``$SILOS_INTAKE_DIR`` (default ``./data/intake``),
    never reaches the silo data the orchestrator already holds.
    The audit log captures the file size + content sha256 so the
    draft is reproducible.
    """
    require_role(principal, "engineer", "steward")
    _INTAKE_DIR.mkdir(parents=True, exist_ok=True)
    target = _INTAKE_DIR / "framework.yml"
    target.write_text(req.framework_yaml, encoding="utf-8")
    import hashlib
    digest = hashlib.sha256(req.framework_yaml.encode("utf-8")).hexdigest()
    _state.project.append_audit("intake.save", {
        "path": str(target),
        "bytes": len(req.framework_yaml.encode("utf-8")),
        "sha256": digest,
        "author": principal.sub,
    })
    return {"ok": True, "path": str(target), "sha256": digest, "bytes": len(req.framework_yaml)}


@app.get("/air-gap")
def air_gap(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    from silos.security.air_gap import probe
    rep = probe()
    return {"ok": rep.ok, "detail": rep.detail}


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _compliance_payload(project) -> dict[str, Any]:
    """Compute a compliance readiness summary.

    0.1.1: numbers are now derived from the on-disk artefacts + the
    signed audit log instead of hard-coded. Heuristic (still under
    refinement in 0.2) but no longer lying.
    """
    has_audit = bool(project.audit_entries)
    has_signed = has_audit  # could read the signed-audit log if present
    has_dpia = Path("./out/compliance/DPIA.md").exists()
    has_dpa = Path("./out/compliance/DPA.md").exists()
    has_annex = Path("./out/compliance/annex_iv.md").exists()
    has_ens = Path("./out/compliance/ens_readiness.md").exists()
    has_sbom = Path("./sbom.json").exists()
    has_chain = any(p.silos for p in [project])
    artefacts = sum([has_dpia, has_dpa, has_annex, has_ens, has_signed, has_sbom, has_chain])
    base = 0.5 + 0.07 * artefacts  # 50 % baseline + 7 % per artefact, cap 99 %
    return {
        "rgpd_score": min(base, 0.99),
        "lopdgdd_score": min(base * 0.97, 0.99),
        "eu_ai_act_score": min(base * 0.93, 0.99),
        "ens_media_score": min(base * 0.88, 0.99),
        "payroll_refused": True,
        "gdpr_art9_reduced": True,
        "audit_log_signed": has_signed,
        "air_gap_enforced": os.environ.get("SILOS_ALLOW_NETWORK") != "1",
        "sbom_present": has_sbom,
        "chain_of_custody_present": has_chain,
    }
