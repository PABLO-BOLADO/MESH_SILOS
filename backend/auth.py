"""Auth — multi-user, JWT-shaped, locally-signed.

Replaces the previous single-secret HMAC scheme. The /auth/token
endpoint now requires a username + password pair; passwords are
hashed with Argon2 (memory-hard). Tokens are still HMAC-SHA256
signed (so we don't pull PyJWT just for HS256) but the *payload*
is now a full JWT-shaped object with ``iat``, ``nbf``, ``exp``,
``aud``, ``iss``, ``jti`` claims.

User accounts are stored in a small SQLite file under
``$SILOS_AUTH_DB`` (default ``./.silos/auth.sqlite``). On first run
a ``bootstrap`` CLI command seeds an initial admin from
``$SILOS_BOOTSTRAP_USER`` / ``$SILOS_BOOTSTRAP_PASSWORD`` (random
if unset). Subsequent accounts are created via the steward-only
``POST /auth/users`` endpoint.

Roles
-----
- ``steward``   — full read + write + user management
- ``engineer``  — read + register silos + start weaves
- ``reviewer``  — read + accept/reject pairs
- ``auditor``   — read-only across audit + compliance
"""

from __future__ import annotations

import base64
import hmac
import json
import os
import secrets
import sqlite3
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

    Reads ``$SILOS_API_SECRET``; if unset, generates a random secret
    bound to the lifetime of this Python interpreter — good enough
    for dev, never good enough for prod. Operators must set this
    env var in any deployment that survives a restart.
    """
    s = os.environ.get("SILOS_API_SECRET")
    if not s:
        # 32 random bytes encoded as base64 — survives env-var round-trips
        # through shells that mangle non-printable chars.
        s = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
    return s.encode("utf-8")


# ---------------------------------------------------------------------------
# Password hashing.
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _hasher() -> PasswordHasher:
    # OWASP-recommended parameters for argon2id (2024 baseline).
    return PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=4)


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
        self._path = Path(path or os.environ.get("SILOS_AUTH_DB", "./.silos/auth.sqlite"))
        self._path.parent.mkdir(parents=True, exist_ok=True)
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
        ``$SILOS_AUTH_DB`` resolution logic.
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

    def authenticate(self, username: str, password: str) -> str:
        """Return the user's role on success; raise :class:`SilosError` on failure."""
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

    def disable_user(self, username: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("UPDATE users SET disabled = 1 WHERE username = ?", (username,))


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


def verify_token(token: str) -> Principal:
    """Verify a token's signature + standard time claims.

    Raises :class:`SilosError` on any failure. We don't pull PyJWT
    just for HS256 — 30 lines of stdlib does the job.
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
    return Principal(
        sub=str(payload["sub"]),
        role=str(payload["role"]),
        expires_at=float(payload["exp"]),
        issued_at=float(payload.get("iat", now)),
        jti=str(payload.get("jti", "")),
    )


def require_role(principal: Principal, *allowed: str) -> None:
    if principal.role not in allowed:
        raise make_error(
            E005_FORBIDDEN,
            f"Role {principal.role!r} insufficient; need one of {allowed}",
            http_status=403,
        )


# ---------------------------------------------------------------------------
# Bootstrap.
# ---------------------------------------------------------------------------


def bootstrap_admin(store: UserStore) -> str | None:
    """Seed an initial admin from $SILOS_BOOTSTRAP_USER / _PASSWORD.

    Idempotent: if the username already exists, returns None without
    touching it. Returns the username on first-time creation so the
    operator sees the seed in the logs.

    Production hardening (v0.6.1): when no bootstrap credentials are
    configured and no user exists yet, we generate a random password —
    but we NO LONGER PRINT IT. Printing a live credential to stderr
    means it lands in whatever captures stdout/stderr: container logs,
    journald, CI output, a bug report attachment. The password is
    written once to a 0600 file instead, and the operator is told
    where to read it. Set ``$SILOS_BOOTSTRAP_PASSWORD_FILE`` to control
    that path, or set ``$SILOS_BOOTSTRAP_USER`` / ``_PASSWORD`` to
    manage the first admin yourself.
    """
    user = os.environ.get("SILOS_BOOTSTRAP_USER")
    pw = os.environ.get("SILOS_BOOTSTRAP_PASSWORD")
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
                "SILOS_BOOTSTRAP_PASSWORD_FILE",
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
            os.chmod(str(out_path), 0o600)
            message = (
                f"[auth] bootstrap admin created: user={user!r}; "
                f"credentials written to {out_path} (mode 0600). "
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
    try:
        store.create_user(user, pw, "steward")
        return user
    except Exception:
        return None
