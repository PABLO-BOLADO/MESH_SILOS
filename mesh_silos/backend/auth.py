"""Auth — multi-user, JWT-shaped, locally-signed.

Replaces the previous single-secret HMAC scheme. The /auth/token
endpoint now requires a username + password pair; passwords are
hashed with Argon2 (memory-hard). Tokens are still HMAC-SHA256
signed (so we don't pull PyJWT just for HS256) but the *payload*
is now a full JWT-shaped object with ``iat``, ``nbf``, ``exp``,
``aud``, ``iss``, ``jti`` claims.

User accounts are stored in a small SQLite file under
``$MESH_AUTH_DB`` (default ``./.silos/auth.sqlite``). On first run
a ``bootstrap`` CLI command seeds an initial admin from
``$MESH_BOOTSTRAP_USER`` / ``$MESH_BOOTSTRAP_PASSWORD`` (random
if unset). Subsequent accounts are created via the steward-only
``POST /auth/users`` endpoint.

Roles
-----
- ``steward``   — full read + write + user management
- ``engineer``  — read + register/remove silos + start weaves + intake
- ``reviewer``  — read + accept/reject pairs
- ``auditor``   — read-only across audit + compliance

Separation of duties: ``engineer`` may **not** submit review
decisions. An engineer builds the candidate pairs; a ``reviewer``
(or a ``steward``) must accept or reject them. That is what stops
the same human from grading their own work — the control an
evidence-of-compliance product has to be able to demonstrate.

The authoritative roles x endpoints matrix is :data:`ROLE_MATRIX`
(``ROLE_MATRIX_VERSION = 1

| endpoint                          | steward | engineer | reviewer | auditor | summary |
|-----------------------------------|:-------:|:--------:|:--------:|:-------:|---------|
| GET /healthz                      | public  | public   | public   | public  | Liveness probe. |
| GET /healthz/deep                 | yes     | yes      | yes      | yes     | Dependency healthcheck (auth-protected). |
| GET /metrics                      | public  | public   | public   | public  | Prometheus metrics. |
| GET /version                      | public  | public   | public   | public  | Version + air-gap state. |
| POST /auth/token                  | public  | public   | public   | public  | Exchange user+password for a token. |
| POST /auth/logout                 | yes     | yes      | yes      | yes     | Revoke this token's jti. |
| GET /auth/users                   | yes     | -        | -        | -       | List accounts. |
| POST /auth/users                  | yes     | -        | -        | -       | Create an account. |
| DELETE /auth/users/{username}     | yes     | -        | -        | -       | Disable an account and revoke its live tokens. |
| GET /overview                     | yes     | yes      | yes      | yes     | Dashboard counters. |
| GET /silos                        | yes     | yes      | yes      | yes     | List registered silos, as summaries. |
| GET /silos/{name}/assets          | yes     | yes      | yes      | yes     | One page of a silo's asset catalogue, with its columns. |
| GET /pairs                        | yes     | yes      | yes      | yes     | Paged candidate pairs. |
| GET /graph                        | yes     | yes      | yes      | yes     | The table-level relationship graph and the bridges between silos. |
| GET /audit                        | yes     | yes      | yes      | yes     | Paged audit log. |
| GET /jobs                         | yes     | yes      | yes      | yes     | List weave jobs. |
| GET /jobs/{job_id}                | yes     | yes      | yes      | yes     | One weave job. |
| GET /compliance                   | yes     | yes      | yes      | yes     | Compliance posture. |
| GET /compliance/{doc_name}        | yes     | yes      | yes      | yes     | Download DPIA/DPA. |
| GET /artifacts                    | yes     | yes      | yes      | yes     | List weave artefacts. |
| GET /artifacts/{name}             | yes     | yes      | yes      | yes     | Download one artefact. |
| GET /air-gap                      | yes     | yes      | yes      | yes     | Air-gap verification probe. |
| POST /silos                       | yes     | yes      | -        | -       | Register a silo. |
| DELETE /silos/{name}              | yes     | yes      | -        | -       | Unregister a silo. |
| POST /jobs/weave                  | yes     | yes      | -        | -       | Launch a weave. |
| POST /review                      | yes     | -        | yes      | -       | Record an accept/reject decision. Engineers are excluded on purpose: they build the candidate pairs, a reviewer grades them. |
| POST /pairs/direction             | yes     | -        | yes      | -       | Override the cardinality of a promoted pair. Engineers are excluded for the same reason as POST /review: they build the pairs. |
| POST /intake/save                 | yes     | yes      | -        | -       | Persist the framework draft. |
| POST /intake/document             | yes     | yes      | -        | -       | Extract text from a local PDF/DOCX/image and persist the redacted result. Analysts do not get to read the raw document, only the redacted text. |
| GET /intake/capabilities          | yes     | yes      | yes      | yes     | Which document formats this installation can actually decode right now. |
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import stat
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from .errors import E004_UNAUTHORIZED, E005_FORBIDDEN, make_error

# ---------------------------------------------------------------------------
# Constants.
# ---------------------------------------------------------------------------

VALID_ROLES = ("steward", "engineer", "reviewer", "auditor")

_AUDIENCE = "silos.api"
_ISSUER = "silos.local"


@dataclass
class Principal:
    sub: str
    role: str  # one of VALID_ROLES
    expires_at: float
    issued_at: float
    jti: str


# ---------------------------------------------------------------------------
# Secret resolution.
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _secret() -> bytes:
    """Resolve the HMAC secret once per process.

    Reads ``$MESH_API_SECRET``; if unset, generates a random secret
    bound to the lifetime of this Python interpreter — good enough
    for dev, never good enough for prod. Operators must set this
    env var in any deployment that survives a restart.
    """
    s = os.environ.get("MESH_API_SECRET")
    if not s:
        # 32 random bytes encoded as base64 — survives env-var round-trips
        # through shells that mangle non-printable chars.
        s = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
        # Fire once (the whole function is ``lru_cache``d), at the moment
        # the first token is issued or verified. ``/healthz/deep`` already
        # reports this as ``checks.auth.secret_pinned=false``, but an
        # operator who never calls that endpoint would otherwise learn
        # about it only when every session dies on the next restart.
        logging.getLogger("silos.api").warning(
            "MESH_API_SECRET is unset: this process minted a random API "
            "secret. Every token it issues becomes invalid the moment the "
            "process restarts, and a second worker process will reject "
            "them. Set MESH_API_SECRET to a fixed value in any deployment "
            "that outlives a single process (see /healthz/deep -> "
            "checks.auth)."
        )
    return s.encode("utf-8")


# ---------------------------------------------------------------------------
# Password hashing.
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _hasher() -> PasswordHasher:
    # OWASP-recommended parameters for argon2id (2024 baseline).
    return PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=4)


# ---------------------------------------------------------------------------
# Account-status cache.
#
# ``verify_token`` must know whether the subject is still enabled. Doing
# that with one SQLite SELECT per request costs a connection setup per
# request (we open a fresh connection each time), which is real latency
# on the hot path for a cheap boolean. We therefore memoise
# "exists && !disabled" for ``$MESH_AUTH_STATUS_CACHE_TTL`` seconds
# (default 30) and invalidate the entry on every write path we own, so
# the supported way to change an account (the API) is effective
# immediately. Rows edited by hand straight into the SQLite file are
# picked up within one TTL — see the limitation note in the README of
# this module's callers.
# ---------------------------------------------------------------------------

_STATUS_CACHE_LOCK = threading.Lock()
# (db path, username) -> (cache_until_epoch, is_active)
_STATUS_CACHE: dict[tuple[str, str], tuple[float, bool]] = {}


def status_cache_ttl() -> float:
    """Seconds to memoise an account's enabled flag. ``0`` disables it."""
    raw = os.environ.get("MESH_AUTH_STATUS_CACHE_TTL", "30")
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return 30.0


def invalidate_status_cache(db_path: str | None = None, username: str | None = None) -> None:
    """Drop cached account status.

    Called by every mutating :class:`UserStore` method so a change made
    through the API never waits for the TTL. ``(None, None)`` wipes
    everything.
    """
    with _STATUS_CACHE_LOCK:
        if db_path is None and username is None:
            _STATUS_CACHE.clear()
            return
        stale = [
            k
            for k in _STATUS_CACHE
            if (db_path is None or k[0] == db_path) and (username is None or k[1] == username)
        ]
        for k in stale:
            del _STATUS_CACHE[k]


# ---------------------------------------------------------------------------
# Logged-out token denylist.
#
# A logout has to kill *that* token, not every token of that user, and
# it must not wait for ``exp``. ``jti`` is the only handle we have, so we
# keep a set of revoked ids in memory. Deliberately NOT cached: a plain
# dict lookup costs ~100 ns and a cache here would weaken the control it
# exists to provide. Entries are pruned once they expire, so the set is
# bounded by (logouts per hour) and cannot grow without limit.
#
# Limitation: the denylist lives in the worker process. It does not
# survive a restart and is not shared between workers of a multi-process
# deploy — same single-process assumption the in-memory rate limiter and
# the project state already make.
# ---------------------------------------------------------------------------

_REVOKED_LOCK = threading.Lock()
_REVOKED_JTI: dict[str, float] = {}


def _prune_revoked(now: float) -> None:
    for jti in [j for j, exp in _REVOKED_JTI.items() if exp <= now]:
        del _REVOKED_JTI[jti]


def revoke_jti(jti: str, expires_at: float) -> None:
    """Blacklist one token id until the token would have expired anyway."""
    if not jti:
        return
    now = time.time()
    with _REVOKED_LOCK:
        _prune_revoked(now)
        _REVOKED_JTI[jti] = max(float(expires_at), now)


def is_jti_revoked(jti: str) -> bool:
    if not jti:
        return False
    with _REVOKED_LOCK:
        _prune_revoked(time.time())
        return jti in _REVOKED_JTI


# ---------------------------------------------------------------------------
# User store (SQLite-backed, thread-safe).
# ---------------------------------------------------------------------------


class UserStore:
    """Minimal SQLite-backed user store.

    Schema: ``users(username TEXT PK, password_hash TEXT, role TEXT,
    created_at REAL, disabled INTEGER)``. Single-process; for
    multi-tenant deploys, swap for the operator's IdP (Keycloak,
    Auth0, Azure AD).
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = Path(path or os.environ.get("MESH_AUTH_DB", "./.silos/auth.sqlite"))
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # Resolved once: ``is_active`` runs on every authenticated
        # request and ``Path.resolve()`` is a real filesystem call
        # (measurably slow when the store lives on a synced/network
        # share), so it must not be on the hot path.
        self._cache_key = str(self._path.resolve())
        self._lock = threading.Lock()
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._path, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        return c

    @property
    def path(self) -> Path:
        """Filesystem location of the user database.

        Exposed so callers (e.g. :func:`bootstrap_admin`) can place
        bootstrap secrets next to it without duplicating the
        ``$MESH_AUTH_DB`` resolution logic.
        """
        return self._path

    def _init_schema(self) -> None:
        with self._lock, self._conn() as c:
            c.execute(
                """CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    disabled INTEGER NOT NULL DEFAULT 0
                )"""
            )

    # ---- CRUD -------------------------------------------------------------

    def create_user(self, username: str, password: str, role: str) -> None:
        if role not in VALID_ROLES:
            raise make_error(E005_FORBIDDEN, f"Unknown role {role!r}", http_status=403)
        if len(username) < 3 or len(username) > 64:
            raise make_error(E005_FORBIDDEN, "Username must be 3-64 chars", http_status=400)
        if len(password) < 12:
            raise make_error(E005_FORBIDDEN, "Password must be >= 12 chars", http_status=400)
        h = _hasher().hash(password)
        with self._lock, self._conn() as c:
            try:
                c.execute(
                    "INSERT INTO users(username, password_hash, role, created_at, disabled) VALUES (?, ?, ?, ?, 0)",
                    (username, h, role, time.time()),
                )
            except sqlite3.IntegrityError:
                raise make_error(E005_FORBIDDEN, f"User {username!r} already exists", http_status=409)
        # A user that was "missing" may now exist; drop the negative cache.
        invalidate_status_cache(self._cache_key, username)

    def authenticate(self, username: str, password: str) -> str:
        """Return the user's role on success; raise :class:`MeshSilosError` on failure."""
        with self._lock, self._conn() as c:
            row = c.execute(
                "SELECT password_hash, role, disabled FROM users WHERE username = ?",
                (username,),
            ).fetchone()
        if not row:
            # Constant-time-ish: hash a dummy to avoid timing oracles on username existence.
            _hasher().hash("__dummy__")
            raise make_error(E004_UNAUTHORIZED, "Invalid credentials", http_status=401)
        if row["disabled"]:
            raise make_error(E004_UNAUTHORIZED, "User disabled", http_status=401)
        try:
            _hasher().verify(row["password_hash"], password)
        except (VerifyMismatchError, InvalidHashError):
            raise make_error(E004_UNAUTHORIZED, "Invalid credentials", http_status=401)
        return row["role"]

    def list_users(self) -> list[dict]:
        with self._lock, self._conn() as c:
            rows = c.execute("SELECT username, role, created_at, disabled FROM users ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    def get_user(self, username: str) -> dict | None:
        """Return the user row, or ``None`` when the account is gone.

        Unlike the cached :meth:`is_active`, this always hits the
        database: callers use it to tell "no such user" (404) apart
        from "existing but disabled" (200).
        """
        with self._lock, self._conn() as c:
            row = c.execute(
                "SELECT username, role, created_at, disabled FROM users WHERE username = ?",
                (username,),
            ).fetchone()
        return dict(row) if row else None

    def is_active(self, username: str) -> bool:
        """True when the account exists **and** is not disabled.

        This is the check :func:`verify_token` runs on every request, so
        it is memoised for :func:`status_cache_ttl` seconds (30 s by
        default). Every write path invalidates the entry, therefore
        disabling an account through the API takes effect on the very
        next request; a hand-edited SQLite row is honoured within one
        TTL.
        """
        key = (self._cache_key, username)
        ttl = status_cache_ttl()
        now = time.time()
        if ttl > 0:
            with _STATUS_CACHE_LOCK:
                hit = _STATUS_CACHE.get(key)
                if hit is not None and hit[0] > now:
                    return hit[1]
        with self._lock, self._conn() as c:
            row = c.execute("SELECT disabled FROM users WHERE username = ?", (username,)).fetchone()
        active = row is not None and not row["disabled"]
        if ttl > 0:
            with _STATUS_CACHE_LOCK:
                _STATUS_CACHE[key] = (now + ttl, active)
        return active

    def disable_user(self, username: str) -> bool:
        """Disable an account. Returns ``False`` when it does not exist.

        The flag alone is not enough to stop the holder: tokens issued
        before this call stay valid until ``exp`` unless
        :func:`verify_token` re-checks the store — which it does. This
        method therefore also drops the cached status so the revocation
        is immediate rather than TTL-delayed.
        """
        with self._lock, self._conn() as c:
            cur = c.execute("UPDATE users SET disabled = 1 WHERE username = ?", (username,))
            changed = cur.rowcount > 0
        invalidate_status_cache(self._cache_key, username)
        return changed


# ---------------------------------------------------------------------------
# Token issuance / verification (JWT-shaped, HMAC-SHA256 signed).
# ---------------------------------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(s: str) -> bytes:
    padding = 4 - (len(s) % 4)
    s = s + ("=" * padding if padding != 4 else "")
    return base64.urlsafe_b64decode(s.encode("ascii"))


def issue_token(sub: str, role: str, ttl_seconds: int = 3600) -> str:
    """Issue a JWT-shaped HS256 token.

    Format: ``<header_b64>.<payload_b64>.<sig_b64>`` — JWT-compatible.
    """
    if role not in VALID_ROLES:
        raise make_error(E005_FORBIDDEN, f"Unknown role {role!r}", http_status=403)
    header = {"alg": "HS256", "typ": "JWT"}
    now = time.time()
    payload = {
        "iss": _ISSUER,
        "aud": _AUDIENCE,
        "sub": sub,
        "role": role,
        "iat": int(now),
        "nbf": int(now),
        "exp": int(now + ttl_seconds),
        "jti": secrets.token_hex(16),
    }
    h_b64 = _b64(json.dumps(header, separators=(",", ":")).encode())
    p_b64 = _b64(json.dumps(payload, separators=(",", ":")).encode())
    msg = f"{h_b64}.{p_b64}".encode()
    sig = hmac.new(_secret(), msg, "sha256").digest()
    return f"{h_b64}.{p_b64}.{_b64(sig)}"


def verify_token(token: str, *, store: UserStore | None = None) -> Principal:
    """Verify a token's signature, time claims and *revocation state*.

    Raises :class:`MeshSilosError` on any failure. We don't pull PyJWT
    just for HS256 — 30 lines of stdlib does the job.

    A valid signature is not sufficient. The subject must still be an
    enabled account (``store.is_active``) and the token must not have
    been revoked by ``POST /auth/logout``. Without those two checks a
    leaver's or a leaked token keeps working for its full 3600 s TTL,
    which is the finding from the 2026-09 audit (F2).

    ``store`` defaults to the process-wide store registered by the app
    (:func:`set_active_store`), so a caller cannot accidentally skip the
    account check by forgetting an argument.
    """
    parts = token.split(".")
    if len(parts) != 3:
        raise make_error(E004_UNAUTHORIZED, "Malformed token", http_status=401)
    h_b64, p_b64, s_b64 = parts
    try:
        header = json.loads(_b64d(h_b64))
        payload = json.loads(_b64d(p_b64))
        sig = _b64d(s_b64)
    except Exception as e:
        raise make_error(E004_UNAUTHORIZED, f"Token decode failed: {e}", http_status=401)
    if header.get("alg") != "HS256":
        raise make_error(E004_UNAUTHORIZED, "Unsupported alg", http_status=401)
    expected = hmac.new(_secret(), f"{h_b64}.{p_b64}".encode(), "sha256").digest()
    if not hmac.compare_digest(expected, sig):
        raise make_error(E004_UNAUTHORIZED, "Invalid signature", http_status=401)
    now = time.time()
    if payload.get("iss") != _ISSUER:
        raise make_error(E004_UNAUTHORIZED, "Bad issuer", http_status=401)
    if payload.get("aud") != _AUDIENCE:
        raise make_error(E004_UNAUTHORIZED, "Bad audience", http_status=401)
    if payload.get("nbf", 0) > now:
        raise make_error(E004_UNAUTHORIZED, "Token not yet valid", http_status=401)
    if payload.get("exp", 0) <= now:
        raise make_error(E004_UNAUTHORIZED, "Token expired", http_status=401)
    if payload.get("role") not in VALID_ROLES:
        raise make_error(E004_UNAUTHORIZED, "Bad role claim", http_status=401)
    jti = str(payload.get("jti", ""))
    # Cheap in-memory check first: a logged-out token must die even if
    # the account row is still perfectly healthy.
    if is_jti_revoked(jti):
        raise make_error(E004_UNAUTHORIZED, "Token revoked by logout", http_status=401)
    sub = str(payload.get("sub", ""))
    if not sub:
        raise make_error(E004_UNAUTHORIZED, "Missing sub claim", http_status=401)
    if not (store or active_store()).is_active(sub):
        raise make_error(E004_UNAUTHORIZED, "User disabled or removed", http_status=401)
    return Principal(
        sub=sub,
        role=str(payload["role"]),
        expires_at=float(payload["exp"]),
        issued_at=float(payload.get("iat", now)),
        jti=jti,
    )


# ---------------------------------------------------------------------------
# Process-wide user store.
#
# One store per worker process, matching the app's single-process
# deployment shape. ``mesh_silos.backend.app`` registers its store at import;
# ``verify_token`` falls back to it so the account check can never be
# skipped by a caller that omits the argument.
# ---------------------------------------------------------------------------

_ACTIVE_STORE: UserStore | None = None


def set_active_store(store: UserStore) -> None:
    global _ACTIVE_STORE
    _ACTIVE_STORE = store


def active_store() -> UserStore:
    global _ACTIVE_STORE
    if _ACTIVE_STORE is None:
        _ACTIVE_STORE = UserStore()
    return _ACTIVE_STORE


# ---------------------------------------------------------------------------
# Role matrix — the single source of truth for endpoint authorization.
#
# Every endpoint's allow-list lives here exactly once. Handlers do not
# restate role names; they call ``require_role(principal, "<key>")``.
# ``tests/integration/test_role_matrix.py`` then (a) walks every cell of
# this table against the live FastAPI app and (b) greps the handler
# source to prove no allow-list was inlined anywhere. That closes the
# loop the 2026-09 security audit found: ``POST /review`` shipped
# "engineer" in its allow-list while the docs said engineers only build
# pairs, so engineers could approve their own candidate pairs.
#
# ``roles == ()``      -> public: no Authorization header needed.
# ``roles == VALID_ROLES`` -> any authenticated principal, role irrelevant.
# ---------------------------------------------------------------------------

ROLE_MATRIX_VERSION = 1


@dataclass(frozen=True)
class EndpointPolicy:
    """One row of the roles x endpoints matrix."""

    key: str  # "POST /silos" — the id handlers pass to require_role()
    method: str
    path: str
    roles: tuple[str, ...]  # empty == public
    summary: str

    @property
    def public(self) -> bool:
        return not self.roles

    @property
    def restricted(self) -> bool:
        """True when a handler must call ``require_role`` for this row."""
        return bool(self.roles) and set(self.roles) != set(VALID_ROLES)

    def allows(self, role: str) -> bool:
        return role in self.roles


_AUTHENTICATED = tuple(VALID_ROLES)
_PUBLIC: tuple[str, ...] = ()

_POLICIES: tuple[EndpointPolicy, ...] = (
    # -- health (public) --------------------------------------------------
    EndpointPolicy("GET /healthz", "GET", "/healthz", _PUBLIC, "Liveness probe."),
    EndpointPolicy("GET /healthz/deep", "GET", "/healthz/deep", _AUTHENTICATED, "Dependency healthcheck (auth-protected)."),
    EndpointPolicy("GET /metrics", "GET", "/metrics", _PUBLIC, "Prometheus metrics."),
    EndpointPolicy("GET /version", "GET", "/version", _PUBLIC, "Version + air-gap state."),
    # -- auth -------------------------------------------------------------
    EndpointPolicy("POST /auth/token", "POST", "/api/auth/token", _PUBLIC, "Exchange user+password for a token."),
    EndpointPolicy("POST /auth/logout", "POST", "/api/auth/logout", _AUTHENTICATED, "Revoke this token's jti."),
    EndpointPolicy("GET /auth/users", "GET", "/api/auth/users", ("steward",), "List accounts."),
    EndpointPolicy("POST /auth/users", "POST", "/api/auth/users", ("steward",), "Create an account."),
    EndpointPolicy(
        "DELETE /auth/users/{username}",
        "DELETE",
        "/api/auth/users/{username}",
        ("steward",),
        "Disable an account and revoke its live tokens.",
    ),
    # -- reads (any authenticated role) ----------------------------------
    EndpointPolicy("GET /overview", "GET", "/api/overview", _AUTHENTICATED, "Dashboard counters."),
    EndpointPolicy("GET /silos", "GET", "/api/silos", _AUTHENTICATED, "List registered silos, as summaries."),
    EndpointPolicy(
        "GET /silos/{name}/assets",
        "GET",
        "/api/silos/{name}/assets",
        _AUTHENTICATED,
        "One page of a silo's asset catalogue, with its columns.",
    ),
    EndpointPolicy("GET /pairs", "GET", "/api/pairs", _AUTHENTICATED, "Paged candidate pairs."),
    EndpointPolicy(
        "GET /graph",
        "GET",
        "/api/graph",
        _AUTHENTICATED,
        "The table-level relationship graph and the bridges between silos.",
    ),
    EndpointPolicy("GET /audit", "GET", "/api/audit", _AUTHENTICATED, "Paged audit log."),
    EndpointPolicy("GET /jobs", "GET", "/api/jobs", _AUTHENTICATED, "List weave jobs."),
    EndpointPolicy("GET /jobs/{job_id}", "GET", "/api/jobs/{job_id}", _AUTHENTICATED, "One weave job."),
    EndpointPolicy("GET /compliance", "GET", "/api/compliance", _AUTHENTICATED, "Compliance posture."),
    EndpointPolicy(
        "GET /compliance/{doc_name}", "GET", "/api/compliance/{doc_name}", _AUTHENTICATED, "Download DPIA/DPA."
    ),
    EndpointPolicy("GET /artifacts", "GET", "/api/artifacts", _AUTHENTICATED, "List weave artefacts."),
    EndpointPolicy(
        "GET /artifacts/{name}", "GET", "/api/artifacts/{name}", _AUTHENTICATED, "Download one artefact."
    ),
    EndpointPolicy("GET /air-gap", "GET", "/air-gap", _AUTHENTICATED, "Air-gap verification probe."),
    # -- writes (role-gated) ---------------------------------------------
    EndpointPolicy("POST /silos", "POST", "/api/silos", ("steward", "engineer"), "Register a silo."),
    EndpointPolicy(
        "DELETE /silos/{name}", "DELETE", "/api/silos/{name}", ("steward", "engineer"), "Unregister a silo."
    ),
    EndpointPolicy("POST /jobs/weave", "POST", "/api/jobs/weave", ("steward", "engineer"), "Launch a weave."),
    EndpointPolicy(
        "POST /review",
        "POST",
        "/api/review",
        ("steward", "reviewer"),
        "Record an accept/reject decision. Engineers are excluded on purpose: "
        "they build the candidate pairs, a reviewer grades them.",
    ),
    EndpointPolicy(
        "POST /pairs/direction",
        "POST",
        "/api/pairs/direction",
        ("steward", "reviewer"),
        "Override the cardinality of a promoted pair. Engineers are excluded "
        "for the same reason as POST /review: they build the pairs.",
    ),
    EndpointPolicy(
        "POST /intake/save", "POST", "/api/intake/save", ("steward", "engineer"), "Persist the framework draft."
    ),
    EndpointPolicy(
        "POST /intake/document",
        "POST",
        "/api/intake/document",
        ("steward", "engineer"),
        "Extract text from a local PDF/DOCX/image and persist the redacted result. "
        "Analysts do not get to read the raw document, only the redacted text.",
    ),
    EndpointPolicy(
        "GET /intake/capabilities",
        "GET",
        "/api/intake/capabilities",
        _AUTHENTICATED,
        "Which document formats this installation can actually decode right now.",
    ),
)

ROLE_MATRIX: dict[str, EndpointPolicy] = {p.key: p for p in _POLICIES}


def render_role_matrix_doc() -> str:
    """Render the matrix as the markdown table embedded in this module's
    docstring.

    The docstring cannot be edited by hand without going stale, because
    ``test_role_matrix.py`` asserts this exact text is present in
    ``auth.__doc__``. Change :data:`ROLE_MATRIX` and the test tells you
    to re-paste.
    """
    lines = [
        f"ROLE_MATRIX_VERSION = {ROLE_MATRIX_VERSION}",
        "",
        "| endpoint                          | steward | engineer | reviewer | auditor | summary |",
        "|-----------------------------------|:-------:|:--------:|:--------:|:-------:|---------|",
    ]
    for p in _POLICIES:
        cells = []
        for role in VALID_ROLES:
            if p.public:
                cells.append("public")
            else:
                cells.append("yes" if p.allows(role) else "-")
        summary = p.summary.replace("\n", " ").replace("|", "\\|")
        lines.append(
            "| {:<33} | {:<7} | {:<8} | {:<8} | {:<7} | {} |".format(
                p.key, cells[0], cells[1], cells[2], cells[3], summary
            )
        )
    return "\n".join(lines)


def require_role(principal: Principal, policy_key: str) -> None:
    """Enforce the :data:`ROLE_MATRIX` row named ``policy_key``.

    Takes a matrix *key*, never a list of role names: the allow-list
    lives in one place, so a handler cannot quietly disagree with the
    documentation. An unknown key fails closed with 403 rather than
    allowing the request.
    """
    policy = ROLE_MATRIX.get(policy_key)
    if policy is None:
        raise make_error(
            E005_FORBIDDEN,
            f"Unknown authorization policy {policy_key!r} — denied (fail closed)",
            http_status=403,
        )
    if not policy.allows(principal.role):
        raise make_error(
            E005_FORBIDDEN,
            f"Role {principal.role!r} insufficient for {policy_key!r}; need one of {policy.roles}",
            http_status=403,
        )


# ---------------------------------------------------------------------------
# Bootstrap.
# ---------------------------------------------------------------------------

#: Windows principals the credentials file is allowed to name besides its
#: owner: LocalSystem (so the host can still administer the file) and the
#: Administrators group (who can read any file anyway by privilege, so
#: granting them adds no exposure).
_WINDOWS_EXTRA_SIDS = ("S-1-5-18", "S-1-5-32-544")

#: SDDL spells the well-known principals as two-letter aliases rather than
#: the numeric SIDs ``icacls`` was given. Both forms mean the same
#: principal, so the read-back is normalised before it is compared — an
#: un-normalised comparison reports a false "NOT RESTRICTED" on a file
#: that is in fact correctly restricted (measured: SDDL came back as
#: ``(A;;FA;;;BA)(A;;FA;;;SY)(A;;FA;;;S-1-5-21-...)``).
_SDDL_ALIASES = {
    "WD": "S-1-1-0",       # Everyone
    "AU": "S-1-5-11",      # Authenticated Users
    "AN": "S-1-5-12",      # Anonymous
    "SY": "S-1-5-18",      # LocalSystem
    "BA": "S-1-5-32-544",  # Administrators
    "BU": "S-1-5-32-546",  # Users
    "BG": "S-1-5-32-545",  # Guests
}


def _windows_owner_sid() -> str | None:
    """The running account's SID, or ``None`` if it cannot be determined.

    ``whoami /user`` prints a locale-dependent header (measured: Spanish on
    the machine this was written on) but a SID has fixed syntax, so the
    SID is found by pattern rather than by reading a translated label.
    """
    try:
        proc = subprocess.run(
            ["whoami", "/user"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    sids = re.findall(r"S-1-\d+(?:-\d+)+", proc.stdout)
    return sids[0] if sids else None


def _windows_dacl(path: Path) -> tuple[set[str], bool] | None:
    """``(principals allowed, dacl is protected)`` for ``path``, or ``None``.

    Read back through ``icacls /save`` because that emits **SDDL** — SID
    strings and SDDL keywords only — which stays parseable on a host whose
    Windows is not English, unlike the plain listing (also measured here:
    that one answers in Spanish). ``None`` means the DACL could not be read
    at all, which is *not* the same answer as "nobody can read it", so
    callers must treat it as unverified.
    """
    tmp = Path(tempfile.mkdtemp(prefix="mesh_silos-dacl-"))
    dump = tmp / "acl.txt"
    try:
        proc = subprocess.run(
            ["icacls", str(path), "/save", str(dump), "/c"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        if proc.returncode != 0 or not dump.exists():
            return None
        raw = dump.read_bytes()
        sddl = None
        for encoding in ("utf-16", "utf-8", "latin-1"):
            try:
                text = raw.decode(encoding)
            except UnicodeDecodeError:
                continue
            sddl = next(
                (ln.strip() for ln in text.splitlines() if ln.strip().startswith("D:")), None
            )
            if sddl is not None:
                break
        if sddl is None:
            return None
        allowed = {
            _SDDL_ALIASES.get(name, name)
            for name in re.findall(r"\(A;;[^;]*;[^;]*;[^;]*;([^)]*)\)", sddl)
        }
        protected = "P" in sddl[2:].split("(")[0]
        return allowed, protected
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        try:
            dump.unlink(missing_ok=True)
            tmp.rmdir()
        except OSError:
            pass


def _restrict_credentials_file(path: Path) -> str:
    """Restrict ``path`` as far as this platform can and describe what is in force.

    The returned sentence is what the caller logs, so it must state a
    *measured* outcome. The previous implementation logged a fixed
    ``(mode 0600)`` while on Windows the file came out ``-rw-rw-rw-``
    (0o666) and world-readable: ``os.chmod`` only toggles the read-only
    attribute there, so the log asserted a control the platform never
    provided. Measured on Windows, both before and after ``chmod(0o600)``:
    ``0o666``.

    POSIX — ``chmod`` then ``stat``: the mode is the control, so the mode
    is what gets reported, and a chmod that did not take is reported as
    such.

    Windows — the mode bits are not enforceable, so the control is the
    file's DACL: inheritance removed and full control granted only to this
    account, SYSTEM and Administrators. It is applied with ``icacls``
    rather than ``ctypes``: on the machine this was written on,
    ``GetNamedSecurityInfoW`` terminates the interpreter (exit
    ``0xC0000409``), so a ctypes implementation could not have been
    verified there at all. The result is read back through the same tool
    (:func:`_windows_dacl`) before anything is claimed.

    The window between creating the file and restricting it cannot be
    closed: ``os.open`` cannot carry a DACL. It is one syscall wide.
    """
    mode = stat.S_IMODE(path.stat().st_mode)
    if os.name != "nt":
        os.chmod(path, 0o600)
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            return f"NOT RESTRICTED - chmod(0o600) left the mode at {mode:04o}"
        return f"mode {mode:04o}, verified by stat: no group/other access"

    owner = _windows_owner_sid()
    if owner is None:
        return (
            f"NOT RESTRICTED - this account's SID could not be determined, so no "
            f"ACL was applied; the file is readable by every account that can reach "
            f"its directory (mode bits are not enforced on Windows and report {mode:04o})"
        )
    expected = {owner, *_WINDOWS_EXTRA_SIDS}
    command = ["icacls", str(path), "/inheritance:r"]
    for sid in sorted(expected):
        command += ["/grant:r", f"*{sid}:(F)"]
    try:
        proc = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=30,
        )
        applied = proc.returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        return f"NOT RESTRICTED - icacls could not be run ({exc})"
    read_back = _windows_dacl(path) if applied else None
    if read_back is None:
        return (
            f"NOT RESTRICTED - the ACL could not be read back to confirm it, so no "
            f"claim is made about who can read this file (mode bits are not enforced "
            f"on Windows and report {mode:04o})"
        )
    allowed, protected = read_back
    if not protected or allowed - expected:
        return (
            f"NOT RESTRICTED - the DACL still grants {sorted(allowed - expected)} "
            f"with inheritance {'active' if not protected else 'removed'}"
        )
    return (
        f"owner-only NTFS ACL, verified by reading the DACL back: "
        f"{sorted(allowed)}, inheritance removed. POSIX mode bits are NOT enforced "
        f"on Windows - this file still reports {mode:04o} and that number is not a "
        f"protection"
    )


def bootstrap_admin(store: UserStore) -> str | None:
    """Seed an initial admin from $MESH_BOOTSTRAP_USER / _PASSWORD.

    Idempotent: if the username already exists, returns None without
    touching it. Returns the username on first-time creation so the
    operator sees the seed in the logs.

    Production hardening (v0.6.1): when no bootstrap credentials are
    configured and no user exists yet, we generate a random password —
    but we NO LONGER PRINT IT. Printing a live credential to stderr
    means it lands in whatever captures stdout/stderr: container logs,
    journald, CI output, a bug report attachment. The password is
    written once to a file instead, and the operator is told
    where to read it. That file is restricted as far as the platform
    allows — mode 0600 on POSIX, an owner-only DACL on Windows, where the
    mode bits are not enforced — and the log line reports which of those
    is actually in force, measured after the write rather than assumed
    (see :func:`_restrict_credentials_file`). Set
    ``$MESH_BOOTSTRAP_PASSWORD_FILE`` to control
    that path, or set ``$MESH_BOOTSTRAP_USER`` / ``_PASSWORD`` to
    manage the first admin yourself.
    """
    user = os.environ.get("MESH_BOOTSTRAP_USER")
    pw = os.environ.get("MESH_BOOTSTRAP_PASSWORD")
    if not user or not pw:
        # Generate a random admin so we never ship a known default.
        if any(r["username"] for r in store.list_users()):
            return None
        user = "admin"
        pw = secrets.token_urlsafe(24)
        store.create_user(user, pw, "steward")

        # Never write the secret to stdout/stderr. Write it once to a
        # 0600 file the operator must delete after first login.
        out_path = Path(
            os.environ.get(
                "MESH_BOOTSTRAP_PASSWORD_FILE",
                str(store.path.parent / "bootstrap-credentials.txt"),
            )
        )
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            # Create with restrictive perms from the start so the secret
            # is never briefly readable by other users on the host.
            fd = os.open(str(out_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(f"username={user}\npassword={pw}\n")
            # 0o600 above is a *request*: POSIX honours it, Windows does
            # not. What is in force afterwards is measured and logged.
            protection = _restrict_credentials_file(out_path)
            message = (
                f"[auth] bootstrap admin created: user={user!r}; "
                f"credentials written to {out_path} ({protection}). "
                f"Delete this file after first login."
            )
        except OSError as e:
            # If we cannot persist the secret anywhere safe we must fail
            # loudly rather than print it or silently lose it.
            message = (
                f"[auth] bootstrap admin created: user={user!r} but the "
                f"credentials could NOT be persisted to {out_path}: "
                f"{e}. The account exists but its password is now "
                f"unknown; delete the user row and re-bootstrap."
            )
        import sys

        print(message, file=sys.stderr)
        return user
    # Idempotent: re-running an explicit bootstrap for a user that already
    # exists is a no-op, not an error. Every OTHER failure - a password below
    # the 12-char floor, an unwritable database, a duplicate race - must
    # surface here rather than be swallowed. The operator sets
    # $MESH_BOOTSTRAP_USER to seed a known admin; the previous bare
    # ``except Exception: return None`` left them believing the account
    # existed when it did not, and there was nothing to tell them otherwise.
    if any(r["username"] == user for r in store.list_users()):
        return None
    store.create_user(user, pw, "steward")
    return user
