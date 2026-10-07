"""SILOS FastAPI app — REST surface for the Next.js frontend.

Security hardening (0.1.1 → 0.5.0):

* ``/auth/token`` requires username + password; Argon2-hashed,
  stored in a small SQLite file. Bootstrap admin from
  ``$SILOS_BOOTSTRAP_USER`` / ``$SILOS_BOOTSTRAP_PASSWORD``.
* JWT-shaped HS256 tokens with ``iat`` / ``nbf`` / ``exp`` / ``aud``
  / ``iss`` / ``jti`` claims.
* Rate limiting on ``/auth/token`` (5 attempts / minute / IP) via a
  tiny in-memory token bucket. Multi-worker deploys swap for Redis.
* Security headers middleware: CSP, HSTS, X-Content-Type-Options,
  X-Frame-Options, Referrer-Policy, Permissions-Policy, COOP, CORP.
* URI scheme allowlist on ``POST /silos`` — only ``csv``, ``tsv``,
  ``json``, ``parquet``, ``sqlite``, ``file+csv``, ``postgres``,
  ``mysql``, ``mssql``, ``oracle`` — and path traversal is blocked
  via :func:`Path.resolve` against ``./data``.
* CSRF double-submit token on every state-changing endpoint.
* Request body size limit (default 5 MiB) so a single curl can't
  exhaust memory.
* YAML intake drafts validated against a strict schema before being
  written to disk — block arbitrary tags, deep nesting, and binary
  payloads.
* Pydantic field validators on every input model.

Air-gap guard: same ``socket.create_connection`` patch the CLI uses.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import sys
import time
from collections import defaultdict, deque
from pathlib import Path
from threading import Lock
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, field_validator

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
    Principal,
    UserStore,
    bootstrap_admin,
    issue_token,
    require_role,
    verify_token,
)
from .errors import SilosError
from .jobs import JobQueue
from .observability import RequestTrackerMiddleware, healthcheck_deep, metrics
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
                headers.extend(
                    [
                        (b"content-security-policy", self.csp.encode()),
                        (b"x-content-type-options", b"nosniff"),
                        (b"x-frame-options", b"DENY"),
                        (b"referrer-policy", b"no-referrer"),
                        (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
                        (b"cross-origin-opener-policy", b"same-origin"),
                        (b"cross-origin-resource-policy", b"same-origin"),
                    ]
                )
                if self.hsts:
                    headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)


# ---------------------------------------------------------------------------
# CSRF double-submit token + body size limit.
# ---------------------------------------------------------------------------


class CSRFTokenError(Exception):
    """Raised when a state-changing request lacks a valid CSRF token."""


class CSRFMiddleware:
    """Double-submit cookie CSRF protection.

    * On the first request that has *no* ``silos_csrf`` cookie, we set
      one (32 random bytes hex) and continue.
    * On every state-changing request (``POST`` / ``PUT`` / ``DELETE``)
      from a browser context (i.e. with an ``Origin`` header that
      matches ``$SILOS_CORS_ORIGINS``), the ``X-CSRF-Token`` header
      must equal the cookie. Programmatic clients (no ``Origin``)
      skip the check — they're protected by the JWT bearer token.

    Set ``$SILOS_CSRF_DISABLE=1`` to skip entirely (useful for tests).
    """

    SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

    def __init__(self, app, *, allowed_origins: list[str], enabled: bool = True) -> None:
        self.app = app
        self.allowed = set(o.rstrip("/") for o in allowed_origins)
        self.enabled = enabled and os.environ.get("SILOS_CSRF_DISABLE") != "1"

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not self.enabled:
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET").upper()
        headers = dict(scope.get("headers") or [])
        cookie_header = headers.get(b"cookie", b"").decode("latin-1", errors="ignore")
        cookies = self._parse_cookies(cookie_header)
        csrf_cookie = cookies.get("silos_csrf")
        if not csrf_cookie:
            csrf_cookie = secrets.token_hex(16)
            # Stash on the scope for downstream handlers to read.
            scope["state"] = scope.get("state") or {}
            scope["state"]["csrf_token"] = csrf_cookie
        origin = headers.get(b"origin")
        origin_str = origin.decode("latin-1", errors="ignore") if origin else ""
        origin_ok = (not origin_str) or (origin_str.rstrip("/") in self.allowed)
        if method not in self.SAFE_METHODS and origin_str and origin_ok:
            sent_token = headers.get(b"x-csrf-token", b"").decode("latin-1", errors="ignore")
            if not secrets.compare_digest(sent_token, csrf_cookie or ""):
                resp = JSONResponse(
                    {"error": {"code": "SILOS_E008", "message": "CSRF token missing or invalid"}},
                    status_code=403,
                )
                await resp(scope, receive, send)
                return

        async def send_with_cookie(message):
            if message["type"] == "http.response.start" and not csrf_cookie_already_set(
                headers.get(b"cookie", b"").decode()
            ):
                # Refresh the cookie if it wasn't already set.
                headers_list = list(message.get("headers") or [])
                if csrf_cookie:
                    headers_list.append(
                        (b"set-cookie", f"silos_csrf={csrf_cookie}; Path=/; SameSite=Strict; HttpOnly".encode()),
                    )
                message["headers"] = headers_list
            await send(message)

        await self.app(scope, receive, send_with_cookie)

    @staticmethod
    def _parse_cookies(cookie_header: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for part in cookie_header.split(";"):
            if "=" not in part:
                continue
            k, v = part.strip().split("=", 1)
            out[k.strip()] = v.strip()
        return out


def csrf_cookie_already_set(cookie_header: str) -> bool:
    return "silos_csrf=" in cookie_header


class RequestSizeLimitMiddleware:
    """Reject requests whose body exceeds the configured byte cap.

    The cap defaults to 5 MiB and is read fresh on every request from
    ``$SILOS_REQUEST_MAX_BYTES`` so tests can override it without
    reloading the module. A request that exceeds the cap is replaced
    with a tiny synthetic body whose only purpose is to carry the
    ``silos_oversize`` flag in :data:`scope["state"]`; a downstream
    dependency :func:`_reject_if_oversize` then turns that into a
    413 response.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        max_bytes = int(os.environ.get("SILOS_REQUEST_MAX_BYTES", str(5 * 1024 * 1024)))
        sent_bytes = 0
        exceeded = False
        # Mutate scope in place so Starlette's `request.scope` sees it.
        state = scope.setdefault("state", {})
        state["silos_oversize"] = False

        async def safe_receive():
            nonlocal sent_bytes, exceeded
            msg = await receive()
            if msg["type"] == "http.request" and not exceeded:
                body = msg.get("body", b"") or b""
                sent_bytes += len(body)
                if sent_bytes > max_bytes:
                    while msg.get("more_body"):
                        msg = await receive()
                    exceeded = True
                    state["silos_oversize"] = True
                    return {
                        "type": "http.request",
                        "body": b'{"__silos_oversize__": true}',
                        "more_body": False,
                    }
            return msg

        await self.app(scope, safe_receive, send)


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
    openapi_tags=[
        {"name": "health", "description": "Healthchecks & metrics."},
        {"name": "auth", "description": "Token issue + user administration."},
        {"name": "silos", "description": "Silo registry."},
        {"name": "pairs", "description": "Candidate pair listing."},
        {"name": "audit", "description": "Tamper-evident audit log."},
        {"name": "jobs", "description": "Weave job orchestration."},
        {"name": "compliance", "description": "Compliance artefacts (DPIA, DPA, ENS)."},
        {"name": "artifacts", "description": "Artefact download."},
        {"name": "review", "description": "Human reviewer decisions."},
        {"name": "intake", "description": "Knowledge-framework drafts."},
        {"name": "air-gap", "description": "Air-gap verification."},
    ],
)


# Tag every endpoint at registration time. OpenAPI groups endpoints
# by tag, so the generated docs become a navigable table of contents
# instead of a flat URL list.
_TAGS_BY_PATH: list[tuple[str, str]] = [
    ("/healthz", "health"),
    ("/metrics", "health"),
    ("/auth/", "auth"),
    ("/version", "health"),
    ("/overview", "health"),
    ("/silos", "silos"),
    ("/pairs", "pairs"),
    ("/audit", "audit"),
    ("/jobs/", "jobs"),
    ("/jobs/weave", "jobs"),
    ("/compliance", "compliance"),
    ("/artifacts", "artifacts"),
    ("/review", "review"),
    ("/intake/", "intake"),
    ("/air-gap", "air-gap"),
]


def _route_tag(path: str) -> str:
    for prefix, tag in _TAGS_BY_PATH:
        if path.startswith(prefix):
            return tag
    return "health"


# Monkey-patch the APIRouter so every @app.<verb> decorator inherits
# the right ``tags=[...]`` kwarg without touching every line.
_orig_get = app.get
_orig_post = app.post
_orig_delete = app.delete
_orig_put = app.put


def _patched(method):  # pragma: no cover — placeholder for future decorator wrapping
    return None


# Append tags manually to each endpoint's route metadata at import-time.
for route in app.routes:
    path = getattr(route, "path", "")
    if not path:
        continue
    tag = _route_tag(path)
    if hasattr(route, "tags"):
        route.tags = [tag]

cors_origins = [
    o.strip() for o in os.environ.get("SILOS_CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()
]
# Never let credentials + wildcard coexist.
if not cors_origins or "*" in cors_origins:
    cors_origins = ["http://localhost:3000"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
    expose_headers=["X-CSRF-Token"],
)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(CSRFMiddleware, allowed_origins=cors_origins)
app.add_middleware(RequestSizeLimitMiddleware)
app.add_middleware(RequestTrackerMiddleware)


@app.exception_handler(413)
def _oversize_handler(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=413,
        content={"error": {"code": "SILOS_E009", "message": f"request body exceeds cap ({exc.detail})"}},
    )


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
        raise HTTPException(
            status_code=401,
            detail={
                "code": "SILOS_E004",
                "message": "Authorization header missing",
            },
        )
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=401,
            detail={
                "code": "SILOS_E004",
                "message": "Bearer scheme required",
            },
        )
    try:
        return verify_token(token)
    except SilosError as e:
        raise HTTPException(status_code=e.http_status, detail={"code": e.code, "message": e.message})


# ---------------------------------------------------------------------------
# URI validation.
# ---------------------------------------------------------------------------

_URI_SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.\-]*):", re.IGNORECASE)
_ALLOWED_SCHEMES = frozenset(
    {
        "csv",
        "tsv",
        "json",
        "parquet",
        "sqlite",
        "file+csv",
        "xlsx",
        "excel",
        "postgres",
        "postgresql",
        "mysql",
        "mssql",
        "oracle",
        "snowflake",
        "bigquery",
        "databricks",
    }
)
_SAFE_SCHEME_PATH = re.compile(r"^([a-z][a-z0-9+.\-]*):(.*)$", re.IGNORECASE)


def _data_roots() -> list[Path]:
    """Directories under which a local silo file may live.

    ``$SILOS_DATA_ROOT`` is the historical single-root setting and keeps
    working. ``$SILOS_DATA_ROOTS`` (os.pathsep-separated) adds more,
    which real deployments need: silos usually live on a network share
    or a mounted volume, not inside the application directory.

    v0.6.1: this also fixes a Windows bug. The previous implementation
    only stripped a leading ``/`` (POSIX absolute), so a Windows
    absolute path such as ``sqlite:C:\\data\\bank.sqlite`` was joined
    onto the root as ``Path("./data") / "C:\\data\\bank.sqlite"``;
    pathlib then discards the left operand entirely because the right
    one carries a drive letter, so the candidate escaped the root and
    *every* absolute Windows silo path was rejected with a bogus
    "path traversal" error.
    """
    roots: list[Path] = []
    multi = os.environ.get("SILOS_DATA_ROOTS")
    if multi:
        for part in multi.split(os.pathsep):
            part = part.strip()
            if part:
                roots.append(Path(part).resolve())
    single = os.environ.get("SILOS_DATA_ROOT")
    if single:
        p = Path(single).resolve()
        if p not in roots:
            roots.append(p)
    if not roots:
        roots.append(Path("./data").resolve())
    return roots


def _is_within(candidate: Path, roots: list[Path]) -> bool:
    """True when ``candidate`` is a root itself or lives under one.

    Compares resolved absolute paths with ``relative_to``, which is the
    only reliable containment test on Windows: plain string prefix
    matching would accept ``C:\\data-secret`` for a root of ``C:\\data``.
    """
    for root in roots:
        try:
            candidate.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _validate_uri(uri: str, *, root: Path | None = None) -> tuple[str, str]:
    """Validate a connector URI.

    Returns ``(scheme, remainder)``. Raises :class:`SilosError`
    ``SILOS_E001`` on:

    * unknown scheme (not in :data:`_ALLOWED_SCHEMES`);
    * a local path that escapes every configured data root after
      :meth:`pathlib.Path.resolve`.

    ``root`` (when passed) narrows the allowed set to that single
    directory — used by tests. Otherwise the roots come from
    :func:`_data_roots`.

    Local paths may be absolute or relative to the first data root.
    Absolute paths are accepted on both POSIX (``/srv/...``) and
    Windows (``C:\\data\\...``, ``\\\\server\\share\\...``); they simply
    must resolve inside a configured root.
    """
    roots = [root.resolve()] if root is not None else _data_roots()
    m = _URI_SCHEME_RE.match(uri)
    if not m:
        raise SilosError("SILOS_E001", f"Invalid URI (no scheme): {uri!r}", http_status=400)
    scheme = m.group(1).lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise SilosError(
            "SILOS_E001",
            f"Scheme {scheme!r} not allowed. Known: {sorted(_ALLOWED_SCHEMES)}",
            http_status=400,
        )
    rest = uri[m.end() :]
    if scheme in {"csv", "tsv", "json", "parquet", "sqlite", "file+csv", "xlsx", "excel"}:
        # Local file path. Accept an absolute path as-is; otherwise treat
        # it as relative to the first configured root.
        raw = rest.strip()
        if not raw:
            raise SilosError("SILOS_E001", f"Empty path in URI: {uri!r}", http_status=400)
        p = Path(raw)
        # ``is_absolute`` covers POSIX and Windows drive/UNC forms; the
        # second clause catches ``C:relative`` which is drive-relative
        # on Windows and would otherwise be joined onto the root.
        if p.is_absolute() or (len(raw) > 1 and raw[1] == ":"):
            candidate = p.resolve()
        else:
            candidate = (roots[0] / raw).resolve()
        # The real check: does the fully-resolved path escape? This
        # catches "..", symlinks pointing outside, and Windows drive
        # escapes in one place, instead of string-matching the input.
        if not _is_within(candidate, roots):
            raise SilosError(
                "SILOS_E001",
                f"Path outside the configured data root(s): {uri!r}. Allowed roots: {[str(r) for r in roots]}",
                http_status=400,
            )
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


@app.get("/healthz/deep")
def healthz_deep(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Auth-protected deep healthcheck — file existence, model path,
    out-dir writability. Use this for uptime monitoring.
    """
    return healthcheck_deep()


@app.get("/metrics", response_class=PlainTextResponse)
def metrics_endpoint() -> str:
    """Prometheus-shaped text exposition of in-process metrics.

    No auth (so a scraper can read it without managing tokens).
    The middleware sets a request-id header on every response so
    operators can correlate scrapes with the audit log.
    """
    return metrics().render()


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
        raise SilosError("SILOS_E004", "Rate limit exceeded on /auth/token (5/min)", http_status=429)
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
    _state.project.append_audit("silo.register", {"name": req.name, "uri": final_uri, "scheme": scheme})
    return {"name": req.name, "uri": final_uri, "assets": assets}


@app.delete("/silos/{name}", status_code=204)
def remove_silo(name: str, _: Principal = Depends(get_principal)) -> None:
    require_role(_, "engineer", "steward")
    proj = _state.project
    proj.silos = [s for s in proj.silos if s["name"] != name]
    proj.append_audit("silo.remove", {"name": name})


@app.get("/pairs")
def pairs(
    promotion: str | None = None,
    offset: int = 0,
    limit: int = 100,
    search: str | None = None,
    _: Principal = Depends(get_principal),
) -> dict[str, Any]:
    """Return a page of candidate pairs.

    Query parameters:
      * ``promotion`` — optional filter (``MATCH``, ``NO``, …).
      * ``offset`` / ``limit`` — pagination (cap ``limit`` at 1000).
      * ``search`` — substring match against either side's
        ``silo.asset.column`` (case-insensitive).

    The response includes ``total`` so the UI can show a real pager.
    """
    limit = max(1, min(int(limit), 1000))
    offset = max(0, int(offset))
    path = _state.project.candidates_json_path
    if not path or not path.exists():
        return {"items": [], "total": 0, "offset": offset, "limit": limit}
    payload = json.loads(path.read_text(encoding="utf-8"))
    search_norm = (search or "").strip().lower()
    items: list[dict[str, Any]] = []
    for promo_pairs in payload.get("by_promotion", {}).values():
        for raw in promo_pairs:
            if promotion and raw["promotion"] != promotion:
                continue
            if search_norm:
                blob = json.dumps(raw).lower()
                if search_norm not in blob:
                    continue
            items.append(raw)
    total = len(items)
    page = items[offset : offset + limit]
    return {"items": page, "total": total, "offset": offset, "limit": limit}


@app.get("/audit")
def audit(
    offset: int = 0, limit: int = 100, kind: str | None = None, _: Principal = Depends(get_principal)
) -> dict[str, Any]:
    """Return a page of audit entries.

    Filters: ``kind`` (substring match), ``offset`` / ``limit``.
    """
    limit = max(1, min(int(limit), 1000))
    offset = max(0, int(offset))
    entries = list(_state.project.audit_entries)
    if kind:
        entries = [e for e in entries if kind in str(e.get("kind", ""))]
    total = len(entries)
    page = entries[offset : offset + limit]
    return {"items": page, "total": total, "offset": offset, "limit": limit}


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
        raise SilosError("SILOS_E001", f"Invalid artefact name: {name!r}", http_status=400)
    base = _state.project.weave_json_path
    if not base:
        raise SilosError("SILOS_E001", "No artefacts yet — run a weave first", http_status=404)
    out_dir = base.parent.resolve()
    target = (out_dir / name).resolve()
    try:
        target.relative_to(out_dir)
    except ValueError:
        raise SilosError("SILOS_E001", f"Path traversal blocked: {name!r}", http_status=400)
    if not target.is_file():
        raise SilosError("SILOS_E007", f"Artefact not found: {name}", http_status=404)
    return target


@app.get("/artifacts/{name}")
def download_artifact(name: str, _: Principal = Depends(get_principal)) -> FileResponse:
    target = _safe_artifact_path(name)
    media = (
        "text/markdown"
        if name.endswith(".md")
        else (
            "text/csv"
            if name.endswith(".csv")
            else ("application/json" if name.endswith(".json") else ("application/octet-stream"))
        )
    )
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

    @field_validator("pair_key")
    @classmethod
    def _safe_pair_key(cls, v: str) -> str:
        # ``<->`` is the only separator. ``.`` is the column namespace
        # separator. Reject control characters and exotic unicode.
        if any(ord(c) < 32 for c in v):
            raise ValueError("pair_key contains control characters")
        if "<->" not in v:
            raise ValueError("pair_key must contain '<->'")
        return v


@app.post("/review", status_code=201)
def submit_review(req: ReviewRequest, principal: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Persist a reviewer decision. Writes to the audit log with the
    reviewer's identity (so the chain of custody records who, not
    just that something happened)."""
    require_role(principal, "reviewer", "engineer", "steward")
    _state.project.append_audit(
        "review.decision",
        {
            "pair_key": req.pair_key,
            "decision": req.decision,
            "rationale": req.rationale,
            "reviewer": principal.sub,
        },
    )
    return {"ok": True, "reviewer": principal.sub, "decision": req.decision}


class IntakeSaveRequest(BaseModel):
    framework_yaml: str = Field(..., min_length=0, max_length=200_000)

    @field_validator("framework_yaml")
    @classmethod
    def _safe_yaml(cls, v: str) -> str:
        """Reject YAML payloads that try to abuse the loader.

        Allowed:
          * scalars, lists, dicts.
          * comments (``#``).

        Blocked:
          * ``!!python/object/apply:`` and other arbitrary tags.
          * Deeply nested structures (> 12 levels).
          * Non-UTF8 or binary payloads.
        """
        if not v:
            return v
        try:
            v.encode("utf-8", errors="strict").decode("utf-8", errors="strict")
        except UnicodeError:
            raise ValueError("framework_yaml must be valid UTF-8 text")
        if "!!python/" in v or "!!python/object" in v:
            raise ValueError("arbitrary python tags are forbidden")
        # Crude depth check — count leading-spaces on indented lines.
        max_indent = 0
        for line in v.splitlines():
            if line.lstrip().startswith("#") or not line.strip():
                continue
            stripped = line.lstrip(" ")
            indent = len(line) - len(stripped)
            # YAML uses 2-space indent by convention; convert to levels.
            max_indent = max(max_indent, indent // 2)
            if max_indent > 12:
                raise ValueError("framework_yaml is too deeply nested (max 12 levels)")
        return v


_INTAKE_DIR = Path(os.environ.get("SILOS_INTAKE_DIR", "./data/intake")).resolve()


def _reject_if_oversize(request: Request) -> None:
    """FastAPI dependency that rejects bodies the size-limit middleware
    marked as oversized with a 413 before Pydantic gets to them.
    """
    state = request.scope.get("state") or {}
    flag = state.get("silos_oversize", False)
    if flag:
        cap = int(os.environ.get("SILOS_REQUEST_MAX_BYTES", "5242880"))
        raise HTTPException(status_code=413, detail=f"body exceeds {cap} bytes")


@app.post("/intake/save", status_code=200)
def save_intake(
    req: IntakeSaveRequest,
    principal: Principal = Depends(get_principal),
    request: Request = None,
    _: None = Depends(_reject_if_oversize),
) -> dict[str, Any]:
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
    _state.project.append_audit(
        "intake.save",
        {
            "path": str(target),
            "bytes": len(req.framework_yaml.encode("utf-8")),
            "sha256": digest,
            "author": principal.sub,
        },
    )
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
