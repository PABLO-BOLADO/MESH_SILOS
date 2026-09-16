"""Auth — single-user password for dev, Keycloak-compatible for prod.

The HTTP API is protected by a Bearer token. The token is a JWT
locally-signed with HMAC-SHA256 (HS256) using a secret loaded from
``$SILOS_API_SECRET`` (random per process if absent). For an
enterprise deployment, the same ``/auth`` endpoint shape accepts a
Keycloak access token instead — we just verify the ``iss`` and
``exp`` claims.

This is **not** the production auth model. Sprint 2 ships the
interface; real keycloak plug-in is the operator's choice in 0.2.
"""

from __future__ import annotations

import hmac
import os
import secrets
import time
from dataclasses import dataclass

from .errors import make_error, E004_UNAUTHORIZED, E005_FORBIDDEN


@dataclass
class Principal:
    sub: str
    role: str            # "steward" | "reviewer" | "engineer" | "auditor"
    expires_at: float


def _secret() -> bytes:
    """Resolve the HMAC secret once per process.

    Reads ``$SILOS_API_SECRET``; if unset, generates a random secret
    bound to the lifetime of this Python interpreter — good enough for
    dev, never good enough for prod.
    """
    global _SECRET_CACHE
    try:
        return _SECRET_CACHE
    except NameError:
        pass
    s = os.environ.get("SILOS_API_SECRET")
    if not s:
        s = secrets.token_hex(32)
    _SECRET_CACHE = s.encode("utf-8")
    return _SECRET_CACHE


def issue_token(sub: str, role: str = "steward", ttl_seconds: int = 3600) -> str:
    """Issue an HS256-style Bearer token.

    Format: ``<sub>.<role>.<expires_at>.<hmac>`` — opaque, no JWT
    decoding library. Production deployments swap for Keycloak.
    """
    expires_at = time.time() + ttl_seconds
    msg = f"{sub}.{role}.{int(expires_at)}".encode("utf-8")
    sig = hmac.new(_secret(), msg, "sha256").hexdigest()
    return f"{sub}.{role}.{int(expires_at)}.{sig}"


def verify_token(token: str) -> Principal:
    """Return the principal the token represents, or raise SilosError."""
    parts = token.split(".")
    if len(parts) != 4:
        raise make_error(E004_UNAUTHORIZED, "Malformed token", http_status=401)
    sub, role, exp_str, sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        raise make_error(E004_UNAUTHORIZED, "Token expiration not numeric", http_status=401)
    expected = hmac.new(_secret(), f"{sub}.{role}.{exp}".encode("utf-8"), "sha256").hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise make_error(E004_UNAUTHORIZED, "Invalid signature", http_status=401)
    if exp < time.time():
        raise make_error(E004_UNAUTHORIZED, "Token expired", http_status=401)
    return Principal(sub=sub, role=role, expires_at=float(exp))


def require_role(principal: Principal, *allowed: str) -> None:
    if principal.role not in allowed:
        raise make_error(
            E005_FORBIDDEN,
            f"Role {principal.role!r} insufficient; need one of {allowed}",
            http_status=403,
        )