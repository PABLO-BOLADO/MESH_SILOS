"""MESH_SILOS FastAPI app — REST surface for the Next.js frontend.

Security hardening (0.1.1 → 0.5.0):

* ``/auth/token`` requires username + password; Argon2-hashed,
  stored in a small SQLite file. Bootstrap admin from
  ``$MESH_BOOTSTRAP_USER`` / ``$MESH_BOOTSTRAP_PASSWORD``.
* JWT-shaped HS256 tokens with ``iat`` / ``nbf`` / ``exp`` / ``aud``
  / ``iss`` / ``jti`` claims.
* Rate limiting on ``/auth/token`` via a tiny in-memory fixed-window
  limiter with **two independent budgets**: wrong passwords
  (``$MESH_AUTH_RATELIMIT_MAX``, default 5 / 60 s) are counted apart
  from total attempts (``$MESH_AUTH_RATELIMIT_TOTAL_MAX``, default 60),
  so a run of *successful* logins can never lock a legitimate user out.
  The client identity is the TCP peer; ``X-Forwarded-For`` is honoured
  only when the operator opts in with ``$MESH_TRUSTED_PROXY=1``.
  Multi-worker deploys swap for Redis.
* Rate limiting on every state-changing endpoint
  (``$MESH_WRITE_RATELIMIT_MAX``, default 20 / 60 s per
  ``ip | user | route``) — generous enough for interactive use, tight
  enough to stop a write flood.
* Security headers middleware: CSP, HSTS, X-Content-Type-Options,
  X-Frame-Options, Referrer-Policy, Permissions-Policy, COOP, CORP.
* URI scheme allowlist on ``POST /silos``, derived from the connector
  registry rather than a second hand-written list, and a data-root check
  applied to every registered scheme that names a local file — resolved
  via :func:`Path.resolve` against ``$MESH_DATA_ROOT`` (or
  ``$MESH_DATA_ROOTS``) before the connector is opened, so a warehouse
  DSN still works and ``file+json:`` / ``jsonl:`` / ``pq:`` /
  ``sqlalchemy:sqlite:///`` can no longer read outside the root.
* CSRF double-submit token on every state-changing endpoint.
* Request body size limit (default 5 MiB) so a single curl can't
  exhaust memory.
* YAML intake drafts validated against a strict schema before being
  written to disk — block arbitrary tags, deep nesting, and binary
  payloads.
* Pydantic field validators on every input model.
* Token revocation: ``verify_token`` re-checks the user store on
  every request, so disabling an account kills its live tokens
  immediately instead of at ``exp``. ``POST /auth/logout`` revokes
  the calling token's ``jti``.
* Authorization is driven by ``mesh_silos.backend.auth.ROLE_MATRIX`` — one
  declarative roles x endpoints table, enforced by
  ``require_role(principal, "<key>")`` and regression-tested cell by
  cell in ``tests/integration/test_role_matrix.py``. Notably
  ``engineer`` cannot ``POST /review``: engineers build candidate
  pairs, reviewers grade them.

Air-gap guard: ``mesh_silos.security.air_gap.install_air_gap_guard`` closes all
three egress vectors (``socket.create_connection``, ``socket.socket.connect``
and ``socket.getaddrinfo``) before any connector is imported, and
``GET /air-gap`` reports what the *live* guard does rather than a
self-fulfilling stub.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import sys
import tempfile
import time
from collections import defaultdict, deque
from pathlib import Path, PurePosixPath
from threading import Lock
from typing import Any, Callable
from urllib.parse import parse_qs, parse_qsl, unquote, urlencode, urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, field_validator

# Air-gap guard: the single implementation lives in
# ``mesh_silos.security.air_gap`` so the backend, the CLI and the
# ``GET /air-gap`` self-report all agree about what is blocked.
#
# v0.6.3 audit finding F3: this used to patch only
# ``socket.create_connection``, leaving ``socket.socket().connect()``
# and ``socket.getaddrinfo()`` open, and the self-report installed its
# own raising stub so it could never fail. All three vectors are closed
# now, and ``probe()`` exercises the live callables.
#
# Tests set MESH_ALLOW_NETWORK=1 to opt out; that hatch is reported by
# /air-gap and /version instead of being invisible.
#
# Aliased: the ``/air-gap`` endpoint below is a function called
# ``air_gap``, which would rebind the module-level name at import time.
from mesh_silos.security import air_gap as air_gap_guard

# Installed inside an ``if`` on purpose: the late imports below are the
# security mechanism (a connector must not be imported before the guard
# is in place), which is the pattern ruff's E402 exception is for —
# ``mesh_silos/cli.py`` relies on it too. ``install_air_gap_guard`` re-checks
# the hatch itself, so the two conditions cannot disagree.
if os.environ.get("MESH_ALLOW_NETWORK") != "1":
    air_gap_guard.install_air_gap_guard()

# Late imports so the air-gap guard is installed first.
from mesh_silos import __version__
from mesh_silos.compliance.signed_audit_log import SignedAuditLog
from mesh_silos.connectors import open_silo
from mesh_silos.connectors._scheme import _fix_windows_leading_slashes
from mesh_silos.core import CandidatePair
from mesh_silos.i18n import t, tp
from mesh_silos.matching.relationship_graph import build_relationship_graph

from .artefacts import _data_roots, _install_root, _out_dir
from .auth import (
    Principal,
    UserStore,
    bootstrap_admin,
    issue_token,
    require_role,
    revoke_jti,
    set_active_store,
    system_principal,
    verify_token,
)
from .errors import E010_RATE_LIMITED, E011_INVALID_PARAMETER, MeshSilosError
from .jobs import JobQueue
from .observability import RequestTrackerMiddleware, healthcheck_deep, metrics
from .paging import _DEFAULT_PAGE, paginate, silo_summary
from .state import StateManager, load_project_registry

# ---------------------------------------------------------------------------
# Module-level singletons (no lifespan dance — works in TestClient too).
# ---------------------------------------------------------------------------

_state = StateManager()
_queue = JobQueue(_state, out_dir=Path(os.environ.get("MESH_OUT_DIR", "./out/api")))
_user_store = UserStore()
# Registered as the process-wide store so ``verify_token`` cannot be
# called without an account check (see mesh_silos/backend/auth.py).
set_active_store(_user_store)
bootstrap_admin(_user_store)


# ---------------------------------------------------------------------------
# CLI <-> server link (B0).
#
# The CLI and the server each kept their own project state: the CLI writes
# ``mesh_silos.json`` (its registry) and ``out/weave.json`` (its last run),
# while the server's ``ProjectState`` was populated *only* through
# ``POST /api/silos`` and its graph built *only* from a run the server itself
# had served. Measured consequence (``docs/APPLIANCE_AUDIT.md`` §2.1): a project
# the CLI had fully built answered ``/api/silos -> total: 0`` and
# ``/api/graph -> nodes: 0, edges: 0``, and ``/map`` drew "Nothing to draw yet"
# over a crosswalk the CLI had just produced.
#
# The contract, decided here and documented in ``docs/CLOSURE_BACK.md``:
#
#   1. **Startup hydrates the registry.** The silos the CLI registered are
#      loaded into ``ProjectState`` so ``/api/silos``, ``/api/overview`` and
#      ``/api/silos/{name}/assets`` answer for them without re-registration.
#   2. **The crosswalk falls back to the on-disk weave.** When no run has been
#      *served* by this process yet, ``candidates_json_path`` is pointed at the
#      ``weave.json`` the CLI wrote — the same ``by_promotion`` payload a served
#      run produces, so the two are interchangeable and every consumer
#      (``/api/pairs``, ``/api/graph``, ``/api/artifacts``, ``/api/compliance``)
#      agrees.
#
# A served run always wins: hydration never overwrites state a job has set, so
# weaving through the API and hydrating from disk cannot disagree about which
# crosswalk is shown. The on-disk state is read from, in order,
# ``$MESH_PROJECT_ROOT`` and then the configured data root(s) — the directories
# an operator's CLI actually wrote to. The install root is deliberately *not* a
# candidate: loading a checkout's own ``mesh_silos.json`` into every test
# process would be a side effect nobody asked for.
# ---------------------------------------------------------------------------

#: scheme -> engine label, for a local-file connector.
_ENGINE_BY_SCHEME = {
    "csv": "csv", "tsv": "csv",
    "json": "json", "jsonl": "json", "ndjson": "json",
    "parquet": "parquet", "pq": "parquet",
    "xlsx": "xlsx", "excel": "xlsx",
    "sqlite": "sqlite", "sqlite3": "sqlite",
    "mongo": "mongo", "mongodb": "mongo",
}

#: SQLAlchemy dialect -> engine label. The dialect is what names the database.
_ENGINE_BY_DIALECT = {
    "postgresql": "postgres", "postgres": "postgres",
    "mysql": "mysql", "mariadb": "mysql",
    "mssql": "mssql", "oracle": "oracle",
    "duckdb": "duckdb", "sqlite": "sqlite",
    "trino": "trino", "redshift": "redshift",
    "snowflake": "snowflake", "bigquery": "bigquery", "databricks": "databricks",
}

#: File extension -> engine label, for a silo registered as a bare path (the
#: CLI accepts ``silo add data/bank.csv``; a Windows drive letter matches
#: ``_URI_SCHEME_RE`` as a one-letter "scheme", so it is routed here too).
_ENGINE_BY_SUFFIX = {
    ".csv": "csv", ".tsv": "csv",
    ".json": "json", ".jsonl": "json", ".ndjson": "json",
    ".parquet": "parquet", ".pq": "parquet",
    ".xlsx": "xlsx", ".xls": "xlsx",
    ".sqlite": "sqlite", ".sqlite3": "sqlite", ".db": "sqlite",
    ".duckdb": "duckdb",
}


def _engine_from_path(path: str) -> str:
    """Engine label for a silo registered as a filesystem path."""
    return _ENGINE_BY_SUFFIX.get(Path(path).suffix.lower(), "unknown")


def _silo_engine(uri: str) -> str:
    """The engine a registered silo is backed by, as a short stable label.

    Reported per node by ``/api/graph`` so the interface can colour and label by
    engine without knowing the connector registry. Derived from the URI's scheme
    (and, for a SQLAlchemy DSN, its dialect), never from a second hand-written
    list, so a newly registered connector reports its own name rather than
    falling into "unknown". A bare path is inferred from its extension.
    """
    m = _URI_SCHEME_RE.match(uri or "")
    if not m:
        return _engine_from_path(uri)
    scheme = m.group(1).lower()
    # A one-letter "scheme" is a Windows drive letter, not a connector: a bare
    # path like ``C:\data\bank.csv`` must be read as a file, not as scheme "c".
    if len(scheme) == 1:
        return _engine_from_path(uri)
    remainder = uri[m.end():]
    if scheme.startswith("sqlalchemy+"):
        dialect = scheme.split("+", 1)[1].split("+", 1)[0]
        return _ENGINE_BY_DIALECT.get(dialect, dialect or "sqlalchemy")
    if scheme == "sqlalchemy":
        dialect = _dsn_dialect(remainder)
        return _ENGINE_BY_DIALECT.get(dialect, dialect or "sqlalchemy")
    if scheme.startswith("file+"):
        inner = scheme.split("+", 1)[1]
        return _ENGINE_BY_SCHEME.get(inner, inner)
    return _ENGINE_BY_SCHEME.get(scheme, scheme)


def _silo_engines() -> dict[str, str]:
    """``{silo name: engine label}`` for every registered silo."""
    return {
        str(s.get("name") or ""): _silo_engine(str(s.get("uri") or ""))
        for s in _state.project.silos
    }


def _silo_unreadable() -> dict[str, int]:
    """``{silo name: how many catalogue reads failed}``, for the graph.

    Carried into ``/api/graph`` so a database node can say "I have 12 tables
    and I could not read 3 more" instead of looking like a 12-table database.
    Absent (0) for every file silo and for a relational one whose reflection
    went cleanly.
    """
    return {
        str(s.get("name") or ""): int(s.get("unreadable_count") or 0)
        for s in _state.project.silos
        if int(s.get("unreadable_count") or 0) > 0
    }


def _project_roots() -> list[Path]:
    """Candidate project roots for the CLI's on-disk state, in priority order."""
    roots: list[Path] = []
    explicit = os.environ.get("MESH_PROJECT_ROOT")
    if explicit:
        roots.append(Path(explicit).resolve())
    for r in _data_roots():
        if r not in roots:
            roots.append(r)
    return roots


def _weave_candidates() -> list[Path]:
    """Where the CLI's last weave may live, in priority order."""
    candidates: list[Path] = []
    for base in [_out_dir(), *(_r / "out" for _r in _project_roots())]:
        candidate = base / "weave.json"
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


def hydrate_project_state() -> dict[str, Any]:
    """Load the CLI's on-disk project into the server's state (see the block
    above). Idempotent: re-running never duplicates a silo and never overwrites
    a crosswalk a served run already claimed.
    """
    summary: dict[str, Any] = {
        "project_root": None,
        "registry": None,
        "silos_added": 0,
        "weave": None,
    }
    for root in _project_roots():
        registry = root / "mesh_silos.json"
        if not registry.exists():
            continue
        try:
            silos = load_project_registry(registry)
        except (OSError, ValueError) as exc:
            # A malformed registry must not stop startup, but it must not be
            # silent either: say which file and why.
            logging.getLogger("silos.api").warning(
                "ignoring unreadable %s (%s)", registry, exc
            )
            continue
        summary["project_root"] = str(root)
        summary["registry"] = str(registry)
        summary["silos_added"] = _state.absorb_registry(silos)
        break
    for candidate in _weave_candidates():
        if candidate.exists() and _state.adopt_weave(candidate):
            summary["weave"] = str(candidate)
            break
    return summary


#: Run at import, like ``bootstrap_admin`` above and for the same reason: the
#: backend is exercised through ``TestClient`` without a lifespan, so a startup
#: event would never fire in the tests that are supposed to see this.
_hydrated = hydrate_project_state()


# ---------------------------------------------------------------------------
# The API's decision trail (v0.8.38, audit finding F8).
#
# Every API decision used to land in ``ProjectState.audit_entries`` and
# nowhere else: an in-memory list with no file behind it. Measured before
# this change, one ``POST /review`` decision left ``0`` entries after a
# restart and wrote nothing to disk — a reviewer's judgement about a match
# the tool made, recorded in nobody's custody, while
# ``GET /api/compliance`` published ``audit_log_signed: true`` off
# ``bool(audit_entries)``. The UI claimed a signed log the API had never
# written.
#
# The CLI already signs (``mesh_silos/compliance/signed_audit_log.py``) and the
# DPIA claims one Ed25519-signed hash-chained audit log as an implemented
# control. A second, weaker store for API decisions would mean the weaker
# custody covers the *more* consequential decision — a human overriding an
# automated one — and that the artefacts would have to describe two logs.
# So the API appends to the same chain: same ``SignedAuditLog``, same key,
# same anchor, same on-disk format, one custody story.
#
# Fail-closed. If the signed append raises we raise, because a 201 whose
# decision is in no one's custody is the defect, not the fix.
# ---------------------------------------------------------------------------

#: HTTP 503 for "the durable record could not be written". It sits here
#: rather than in ``mesh_silos/backend/errors.py`` because that catalogue is outside
#: this change and has no member for storage unavailability; fold it in
#: the next time the catalogue is edited.
E503_AUDIT_UNWRITABLE = "MESH_E503"

#: Cap on the in-memory mirror that ``GET /api/audit`` pages over. The
#: signed log is the record; this is a read cache, so it is bounded. The
#: bound is published in every ``/api/audit`` response together with the
#: number of entries it has evicted, so eviction can never be silent.
AUDIT_MIRROR_CAP = 2000

#: Serialises the chain head. ``SignedAuditLog.append`` is a
#: read-modify-write of its own ``_prev_hash`` around an unsynchronised
#: file append, and the CLI is single-threaded while this API is not — its
#: sync endpoints run in a threadpool. Two concurrent callers would read
#: the same head, both sign against it, and both write: two entries
#: sharing one ``prev``, which ``verify()`` reports as a broken chain. A
#: custody log whose own concurrency manufactures a tamper alarm is worse
#: than no log, so the critical section spans the head read *and* the
#: write. It lives here rather than inside ``SignedAuditLog`` because that
#: module's line numbers are cited as anchors in the compliance
#: generators, which this change does not own.
_AUDIT_CHAIN_LOCK = Lock()

_audit_mirror_lock = Lock()
_audit_mirror_evicted = 0
_api_signed_log: SignedAuditLog | None = None
_api_signed_log_path: Path | None = None

#: Last result of :func:`_verify_api_signed_log`, keyed on everything that can
#: change the answer: the chain file's identity (path, size, mtime_ns) and the
#: configured anchor. Only the most recent entry is kept — a chain has one
#: current state.
#:
#: The cache exists because ``/api/compliance`` called the verification on every
#: request, and verifying an Ed25519 chain is linear in its length: measured at
#: 1 202 entries in the audit run, 132.6 ms to produce a 0.4 KB body, with the
#: cost growing with the log. A constant-work endpoint had been implemented as an
#: unbounded-work one.
#:
#: It is safe to cache at all only because the key is the file's identity rather
#: than a timestamp: an append changes the size, a same-size rewrite changes the
#: mtime, and a different key is a different anchor. An attacker who can forge
#: both size and mtime owns the filesystem the chain lives on, at which point the
#: chain is already lost — but the key is chosen so that no *ordinary* change is
#: missed, and `tests/integration/test_compliance_verify_cache.py` asserts the
#: invalidation in both directions rather than trusting the argument.
_verify_cache: dict[tuple, tuple[bool, int, bool]] = {}
_verify_cache_lock = Lock()


def _api_audit_log_path() -> Path:
    """Where the API signs its decisions. ``.silos/`` is git-ignored."""
    return Path(os.environ.get("MESH_API_AUDIT_LOG") or "./.silos/api-audit.jsonl")


def _signed_api_log() -> SignedAuditLog:
    """The signed log for API decisions, rebuilt if the path changes.

    Keyed on the resolved path so a caller that repoints
    ``$MESH_API_AUDIT_LOG`` (the test suite does) gets its own chain
    rather than appending into whichever log the first caller opened.
    """
    global _api_signed_log, _api_signed_log_path
    path = _api_audit_log_path()
    if _api_signed_log is not None and _api_signed_log_path == path:
        return _api_signed_log
    with _audit_mirror_lock:
        if _api_signed_log is None or _api_signed_log_path != path:
            path.parent.mkdir(parents=True, exist_ok=True)
            _api_signed_log = SignedAuditLog(path)
            _api_signed_log_path = path
    return _api_signed_log


def _verify_api_signed_log() -> tuple[bool, int, bool]:
    """``(verified, entries, anchored)`` for the API's own chain.

    Measures rather than assumes: a log that does not exist yet, or that
    does not verify, reports ``verified=False``. Callers that publish the
    result must keep that distinction.

    v0.8.38 (F9): this called ``verify()`` with no anchor. ``verify()``
    takes the trust anchor as an argument and does **not** read
    ``$MESH_AUDIT_PUBLIC_KEY_HEX`` itself, so the configured key was
    never compared against anything: the chain kept verifying against
    the ``pub`` recorded inside the very record being verified, which is
    the defect v0.8.36 removed from the CLI path. Setting the anchor in
    the environment made ``audit_log_anchored`` flip to true while the
    comparison it implied was still not happening. The anchor is read
    here and passed in, matching ``_audit_log_facts()`` in
    ``mesh_silos/compliance/generators.py``.

    The result is cached on the chain file's identity — see
    :data:`_verify_cache` for why that key is the safe one and for the measured
    cost it removes. The ``(verified, entries, anchored)`` triple is returned
    unchanged, so a reader still gets the entry count beside the boolean.
    """
    anchor = os.environ.get("MESH_AUDIT_PUBLIC_KEY_HEX", "").strip() or None
    anchored = bool(anchor)
    path = _api_audit_log_path()
    try:
        stat = path.stat()
    except OSError:
        # A log that does not exist yet reports ``verified=False``, which is the
        # distinction a caller must keep. Deliberately not cached: the file
        # appearing is the very next thing that happens.
        return False, 0, anchored

    key = (str(path), stat.st_size, stat.st_mtime_ns, anchor or "")
    with _verify_cache_lock:
        cached = _verify_cache.get(key)
    if cached is not None:
        return cached

    log = _signed_api_log()
    try:
        ok, n = log.verify(expected_pub=anchor)
    except OSError:
        return False, 0, anchored
    result = (ok, n, anchored)
    with _verify_cache_lock:
        # Only the current chain state matters, so the previous entry is
        # dropped rather than accumulated: an unbounded cache on a per-request
        # path would trade one leak for another.
        _verify_cache.clear()
        _verify_cache[key] = result
    return result


def record_audit(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Record one API decision in the signed chain; return a receipt.

    The receipt is what lets a caller tell a durable decision from a
    guess: the chain hash the entry landed on, where the chain lives, and
    whether it is anchored. Raises :class:`MeshSilosError` (503) when the
    signed write fails — the in-memory mirror is then deliberately *not*
    updated either, so nothing reports a decision that was not recorded.
    """
    global _audit_mirror_evicted
    try:
        with _AUDIT_CHAIN_LOCK:
            chain_hash = _signed_api_log().append(kind, payload)
    except Exception as exc:  # noqa: BLE001 - any failure means unrecorded
        raise MeshSilosError(
            E503_AUDIT_UNWRITABLE,
            f"Decision not recorded: the signed audit log at "
            f"{_api_audit_log_path()} could not be written "
            f"({type(exc).__name__}: {exc}). Nothing was applied.",
            http_status=503,
        ) from exc

    # Tag the mirror entry with the custody it actually has: it reached the
    # signed chain above, so it is durable and carries the hash it landed on.
    # Mirror-only events (job.start/end, intake.save/document) append with the
    # default durable=False, so the endpoint can tell the two sets apart.
    _state.project.append_audit(kind, payload, durable=True, chain_hash=chain_hash)
    evicted = 0
    with _audit_mirror_lock:
        entries = _state.project.audit_entries
        if len(entries) > AUDIT_MIRROR_CAP:
            evicted = len(entries) - AUDIT_MIRROR_CAP
            del entries[:evicted]
            _audit_mirror_evicted += evicted
    return {
        "chain_hash": chain_hash,
        "durable": True,
        "path": str(_api_audit_log_path()),
        "anchored": _signed_api_log().is_anchored(),
        "mirror_cap": AUDIT_MIRROR_CAP,
        "evicted_from_mirror": evicted,
    }


def audit_trail_status() -> dict[str, Any]:
    """What a reader of the compliance artefacts needs to know.

    Published by ``/api/audit`` and ``/api/compliance``: the API trail is
    signed and chained on disk, whether that chain is anchored, and
    whether the bounded read mirror has dropped anything. A reader who
    believes their review decisions are in a signed log is owed the path
    of that log; a reader who thinks nothing is lost is owed the eviction
    count.
    """
    path = _api_audit_log_path()
    return {
        "durable": path.exists(),
        "path": str(path),
        "anchored": _signed_api_log().is_anchored(),
        "mirror_cap": AUDIT_MIRROR_CAP,
        "evicted_from_mirror": _audit_mirror_evicted,
    }


# ---------------------------------------------------------------------------
# Security headers middleware.
# ---------------------------------------------------------------------------

_DEFAULT_CSP_TEMPLATE = (
    "default-src 'self'; "
    "script-src 'self'{script_hashes}; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "connect-src 'self'; "
    "font-src 'self' data:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def _load_csp_script_hashes() -> list[str]:
    """Inline-script hashes for the built frontend, if they were generated.

    v0.6.5 — a Next.js ``output: export`` build inlines its hydration
    bootstrap, and ``script-src 'self'`` blocked it. The application
    never hydrated and every route rendered blank; ``npm run build``
    still passed, so only running the server revealed it.

    A per-request nonce cannot fix this: the HTML is produced at build
    time and served as a static file, so there is no request in which
    to inject one. ``sha256-...`` source expressions match an inline
    script by its exact contents, which does survive static hosting.

    ``tools/csp_hashes.py`` regenerates the list after ``npm run build``.
    When the file is absent the policy degrades to the stricter
    ``script-src 'self'`` rather than silently adding ``unsafe-inline``:
    a broken UI is visible, an XSS hole is not.
    """
    path = Path(__file__).with_name("csp_hashes.json")
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    hashes = data.get("unique_hashes") or []
    # Only accept well-formed sha256 expressions; never echo anything
    # else into a security header.
    return [h for h in hashes
            if isinstance(h, str) and re.fullmatch(
                r"'sha256-[A-Za-z0-9+/]{43}={0,2}'", h)]


_CSP_SCRIPT_HASHES = _load_csp_script_hashes()
_DEFAULT_CSP = _DEFAULT_CSP_TEMPLATE.format(
    script_hashes=(" " + " ".join(_CSP_SCRIPT_HASHES))
    if _CSP_SCRIPT_HASHES else ""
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

    * On the first request that has *no* ``mesh_silos_csrf`` cookie, we set
      one (32 random bytes hex) and continue.
    * On every state-changing request (``POST`` / ``PUT`` / ``DELETE``)
      from a browser context (i.e. with an ``Origin`` header that
      matches ``$MESH_CORS_ORIGINS``), the ``X-CSRF-Token`` header
      must equal the cookie. Programmatic clients (no ``Origin``)
      skip the check — they're protected by the JWT bearer token.

    Set ``$MESH_CSRF_DISABLE=1`` to skip entirely (useful for tests).
    """

    SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

    def __init__(self, app, *, allowed_origins: list[str], enabled: bool = True) -> None:
        self.app = app
        self.allowed = set(o.rstrip("/") for o in allowed_origins)
        self.enabled = enabled and os.environ.get("MESH_CSRF_DISABLE") != "1"

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not self.enabled:
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET").upper()
        headers = dict(scope.get("headers") or [])
        cookie_header = headers.get(b"cookie", b"").decode("latin-1", errors="ignore")
        cookies = self._parse_cookies(cookie_header)
        csrf_cookie = cookies.get("mesh_silos_csrf")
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
                    {"error": {"code": "MESH_E008", "message": "CSRF token missing or invalid"}},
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
                        (b"set-cookie", f"mesh_silos_csrf={csrf_cookie}; Path=/; SameSite=Strict; HttpOnly".encode()),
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
    return "mesh_silos_csrf=" in cookie_header


class RequestSizeLimitMiddleware:
    """Reject requests whose body exceeds the configured byte cap.

    The cap defaults to 5 MiB and is read fresh on every request from
    ``$MESH_REQUEST_MAX_BYTES`` so tests can override it without
    reloading the module. A request that exceeds the cap is replaced
    with a tiny synthetic body whose only purpose is to carry the
    ``mesh_silos_oversize`` flag in :data:`scope["state"]`; a downstream
    dependency :func:`_reject_if_oversize` then turns that into a
    413 response.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        max_bytes = int(os.environ.get("MESH_REQUEST_MAX_BYTES", str(5 * 1024 * 1024)))
        sent_bytes = 0
        exceeded = False
        # Mutate scope in place so Starlette's `request.scope` sees it.
        state = scope.setdefault("state", {})
        state["mesh_silos_oversize"] = False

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
                    state["mesh_silos_oversize"] = True
                    return {
                        "type": "http.request",
                        "body": b'{"__silos_oversize__": true}',
                        "more_body": False,
                    }
            return msg

        await self.app(scope, safe_receive, send)


# ---------------------------------------------------------------------------
# Rate limiting — in-memory fixed window, per identity.
#
# Every limiter here keeps *two independent* budgets:
#
# * ``total``   — every request that reaches the guarded surface.
# * ``failure`` — only the events the caller explicitly books as failures.
#
# Keeping them apart is what stops a *legitimate* user from locking
# themselves out. The original single counter mixed both, so the 6th
# **successful** login was answered with a 429 and the brute-force
# protection it provided was pure collateral damage.
# ---------------------------------------------------------------------------

# State-changing verbs. ``PATCH`` is included even though the API has no
# PATCH route today: forgetting to extend this set is the classic way a
# "we limited all writes" claim rots.
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_TRUTHY = frozenset({"1", "true", "yes", "on"})


def _env_int(name: str, default: int) -> int:
    """Read an int from the environment, degrading to ``default``.

    Resolved on *every* call rather than at import so an operator — or a
    test — can retune a live process, the same trick
    ``RequestSizeLimitMiddleware`` uses. A malformed value falls back to
    the default instead of failing the request; an explicit ``0`` is
    honoured and means "deny everything on this surface".
    """
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def _env_flag(name: str, default: bool = False) -> bool:
    """Read a boolean flag. Only ``1/true/yes/on`` are true; anything
    else (including ``0``) is false, so a test can switch a limiter back
    on without clearing the variable."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in _TRUTHY


def _rate_limits_disabled() -> bool:
    """Master switch: ``$MESH_RATE_LIMIT_DISABLE=1`` disables every
    limiter in this module. Escape hatch for load tests and for
    deployments that front MESH_SILOS with their own WAF."""
    return _env_flag("MESH_RATE_LIMIT_DISABLE", False)


class RateLimiter:
    """In-memory fixed-window rate limiter with two independent buckets.

    Suitable for single-process deployment. Multi-worker deploys swap
    for Redis (``slowapi`` is the recommended library). Each window is
    ``window_seconds`` long; each ``(bucket, key)`` pair gets
    ``max_requests`` bookings per window before we answer 429.

    ``max_requests`` / ``window_seconds`` / ``enabled`` are callables so
    the operator can retune the limits without a restart; they are
    resolved on every :meth:`check`.
    """

    TOTAL = "total"
    FAILURE = "failure"

    def __init__(
        self,
        *,
        max_requests: Callable[[], int],
        window_seconds: Callable[[], float],
        enabled: Callable[[], bool],
        failure_max_requests: Callable[[], int] | None = None,
    ) -> None:
        self._max = max_requests
        self._window = window_seconds
        self._enabled = enabled
        self._failure_max = failure_max_requests
        self._lock = Lock()
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def is_enabled(self) -> bool:
        return bool(self._enabled())

    def window(self) -> float:
        return max(0.001, self._window())

    def limit(self, bucket: str = TOTAL) -> int:
        """Bookings allowed per window in ``bucket`` (0 = deny all)."""
        if bucket == self.FAILURE and self._failure_max is not None:
            return max(0, self._failure_max())
        return max(0, self._max())

    def retry_after(self, key: str, bucket: str = TOTAL) -> int:
        """Seconds until the oldest live booking in ``bucket`` expires."""
        window = self.window()
        with self._lock:
            dq = self._hits.get((bucket, key))
            if not dq:
                return max(1, int(window))
            return max(1, int(dq[0] + window - time.time()))

    def check(self, key: str, *, bucket: str = TOTAL) -> bool:
        """Book one slot in ``bucket``. ``False`` → answer 429.

        A rejected booking consumes nothing, so a blocked caller cannot
        push the window further out by hammering.
        """
        if not self.is_enabled():
            return True
        max_requests = self.limit(bucket)
        if max_requests <= 0:
            return False  # operator asked for a closed surface
        window = self.window()
        now = time.time()
        with self._lock:
            dq = self._hits[(bucket, key)]
            while dq and now - dq[0] > window:
                dq.popleft()
            if len(dq) >= max_requests:
                return False
            dq.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def _auth_limiter_enabled() -> bool:
    # ``$MESH_AUTH_RATELIMIT_DISABLE`` keeps its historical meaning (auth
    # surface only) so existing operator scripts and test harnesses do not
    # silently change behaviour.
    return not _rate_limits_disabled() and not _env_flag("MESH_AUTH_RATELIMIT_DISABLE")


# ``/auth/token`` — two budgets per client identity:
#
# * FAILURE ($MESH_AUTH_RATELIMIT_MAX, default 5/window): wrong
#   passwords only. Tight, because that is the brute-force signal.
# * TOTAL ($MESH_AUTH_RATELIMIT_TOTAL_MAX, default 60/window): every
#   attempt. Loose, because each one costs an Argon2 verification and an
#   unbounded flood is a cheap CPU DoS, while a human never issues 60
#   logins a minute.
#
# BEHAVIOUR CHANGE: ``$MESH_AUTH_RATELIMIT_MAX`` now counts *failures*
# only. It used to count successes too, which is precisely what locked
# honest users out of their own API.
_auth_limiter = RateLimiter(
    max_requests=lambda: _env_int("MESH_AUTH_RATELIMIT_TOTAL_MAX", 60),
    window_seconds=lambda: _env_float("MESH_AUTH_RATELIMIT_WINDOW", 60.0),
    enabled=_auth_limiter_enabled,
    failure_max_requests=lambda: _env_int("MESH_AUTH_RATELIMIT_MAX", 5),
)

# Every state-changing endpoint. Keyed by identity *and* route so the
# budget is per endpoint: importing 30 silos cannot starve the reviewer
# accepting pairs on the same box, while a single endpoint still cannot
# be hammered.
_write_limiter = RateLimiter(
    max_requests=lambda: _env_int("MESH_WRITE_RATELIMIT_MAX", 20),
    window_seconds=lambda: _env_float("MESH_WRITE_RATELIMIT_WINDOW", 60.0),
    enabled=lambda: not _rate_limits_disabled(),
)


def _rate_limited_error(
    message: str, limiter: RateLimiter, key: str, bucket: str = RateLimiter.TOTAL
) -> MeshSilosError:
    """Build the 429 in the same envelope every other MESH_SILOS error uses,
    plus a machine-readable ``retry_after`` for operators."""
    return MeshSilosError(
        E010_RATE_LIMITED,
        message,
        http_status=429,
        details={"retry_after": limiter.retry_after(key, bucket)},
    )


def _bearer_subject(scope) -> str:
    """``sub`` of a valid bearer token in ``scope``, else ``anon``.

    Used to bucket writes per *user* rather than per IP: without it an
    unauthenticated flood sharing a NAT or a reverse proxy with an honest
    user would spend that user's budget and lock them out — the same
    denial-of-service the auth bucket split just fixed. Verification here
    is HMAC + JSON, no key derivation, so it stays cheap; any malformed
    token degrades to ``anon`` rather than becoming a 500.
    """
    for raw_key, raw_value in scope.get("headers") or ():
        if raw_key != b"authorization":
            continue
        scheme, _, token = raw_value.decode("latin-1", errors="ignore").partition(" ")
        if scheme.lower() != "bearer" or not token:
            return "anon"
        try:
            return verify_token(token).sub
        except MeshSilosError:
            return "anon"
        except Exception:  # pragma: no cover — defence in depth
            return "anon"
    return "anon"


class WriteRateLimitMiddleware:
    """Cap the request rate of every state-changing endpoint.

    Registered *innermost* (first ``add_middleware`` call below) on
    purpose: a 429 produced here still passes back through CORS and the
    security-headers middleware, so a browser can read the rejection
    instead of reporting an opaque CORS error.

    The bucket key is ``ip | subject | route``:

    * ``ip`` — from :func:`_client_ip`, i.e. the TCP peer unless the
      operator opted into ``$MESH_TRUSTED_PROXY``.
    * ``subject`` — :func:`_bearer_subject`.
    * ``route`` — the matched path *template* (``/silos/{name}``, not
      ``/silos/accounts``), resolved with the router's own compiled
      regexes so a path parameter cannot fan out into a fresh bucket
      per request.

    ``/auth/token`` is exempt: it carries its own two-bucket limiter, and
    counting it here as well would silently re-couple successes to
    failures.
    """

    EXEMPT_PATHS = frozenset({"/api/auth/token"})

    def __init__(self, app) -> None:
        self.app = app
        self._table_source: Any = None
        self._route_table: list[tuple[Any, str]] | None = None

    def _routes(self, root: Any) -> list[tuple[Any, str]]:
        # ``root`` is the FastAPI app. In a middleware stack ``self.app``
        # is only the *next* hop (CORS here), which has no ``routes``, so
        # the route table is read from ``scope["app"]`` — Starlette sets
        # that before running the middleware stack. Cached per source so a
        # reload of ``mesh_silos.backend.app`` cannot leave a stale table behind.
        if self._route_table is None or root is not self._table_source:
            table: list[tuple[Any, str]] = []
            for route in getattr(root, "routes", None) or ():
                path = getattr(route, "path", None)
                matcher = getattr(route, "path_regex", None)
                if path and matcher is not None:
                    table.append((matcher, path))
            self._table_source = root
            self._route_table = table
        return self._route_table

    def route_key(self, path: str, root: Any = None) -> str:
        """Path template for ``path``, or ``path`` itself when unknown."""
        for matcher, template in self._routes(self.app if root is None else root):
            if matcher.match(path):
                return template
        return path

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method", "GET").upper() not in _WRITE_METHODS:
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "/")
        if path in self.EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return
        # Only the peer address and headers are read; the body is left
        # untouched, so a rejected flood costs almost nothing.
        request = Request(scope, receive=receive)
        key = f"{_client_ip(request)}|{_bearer_subject(scope)}|{self.route_key(path, scope.get('app'))}"
        if not _write_limiter.check(key):
            retry_after = _write_limiter.retry_after(key)
            resp = JSONResponse(
                status_code=429,
                content={
                    "code": E010_RATE_LIMITED,
                    "message": f"Write rate limit exceeded ({path})",
                    "details": {"retry_after": retry_after},
                },
                headers={"Retry-After": str(retry_after)},
            )
            await resp(scope, receive, send)
            return
        await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# FastAPI app + middleware.
# ---------------------------------------------------------------------------

app = FastAPI(
    title="MESH_SILOS API",
    description="Local-first virtual silo mapping — REST surface for the MESH_SILOS frontend.",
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
    ("/api/auth/", "auth"),
    ("/version", "health"),
    ("/api/overview", "health"),
    ("/api/silos", "silos"),
    ("/api/pairs", "pairs"),
    ("/api/audit", "audit"),
    ("/api/jobs/", "jobs"),
    ("/api/jobs/weave", "jobs"),
    ("/api/compliance", "compliance"),
    ("/api/artifacts", "artifacts"),
    ("/api/review", "review"),
    ("/api/intake/", "intake"),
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
    o.strip() for o in os.environ.get("MESH_CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()
]
# Never let credentials + wildcard coexist.
if not cors_origins or "*" in cors_origins:
    cors_origins = ["http://localhost:3000"]
# Innermost: every other middleware still sees the request (so 429s show
# up in metrics) *and* still decorates our response — a browser must be
# able to read the rejection instead of reporting an opaque CORS error.
app.add_middleware(WriteRateLimitMiddleware)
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
# Outermost, so it compresses whatever the chain above produced. `/api/silos`
# and `/api/overview` return the whole column catalogue, which is megabytes of
# highly repetitive JSON — a 5 000-table silo is ~2.5 MB uncompressed and a
# small fraction of that gzipped. `minimum_size` leaves tiny responses (health,
# metrics, a single pair) alone, where the header would cost more than it saves.
app.add_middleware(GZipMiddleware, minimum_size=1024)


@app.exception_handler(413)
def _oversize_handler(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=413,
        content={"error": {"code": "MESH_E009", "message": f"request body exceeds cap ({exc.detail})"}},
    )


# ---------------------------------------------------------------------------
# Auth dependency.
# ---------------------------------------------------------------------------


def _trust_forwarded_for() -> bool:
    """Whether the operator declares a trusted reverse proxy in front.

    Off by default: ``X-Forwarded-For`` is an ordinary request header,
    so a direct client can mint a fresh value per request and walk
    straight around an IP-keyed limiter. See :func:`_client_ip`.
    """
    return _env_flag("MESH_TRUSTED_PROXY", False)


def _normalise_ip(value: str) -> str:
    """Canonical form of an IP literal, or ``""`` when it is not one.

    Tolerates the shapes proxies emit in practice — bare IPv4/IPv6,
    ``1.2.3.4:8443`` and ``[2001:db8::1]:443`` — so a malformed or
    hostile header value degrades to "no usable address" instead of
    poisoning the bucket key.
    """
    v = value.strip()
    if v.startswith("[") and "]" in v:  # bracketed IPv6, optional port
        v = v[1 : v.index("]")]
    elif v.count(":") == 1 and "." in v:  # IPv4 with port
        v = v.split(":", 1)[0]
    try:
        return str(ipaddress.ip_address(v))
    except ValueError:
        return ""


def _client_ip(request: Request) -> str:
    """Identity that rate-limit buckets are keyed on.

    Defaults to ``request.client.host`` — the TCP peer — which the
    client cannot forge.

    ``X-Forwarded-For`` is ignored unless the operator sets
    ``$MESH_TRUSTED_PROXY=1``. Opting in is only safe when the reverse
    proxy is the *only* thing that can reach the listening port (bind the
    app to a loopback / private address, or firewall the port); otherwise
    a direct client can still spoof the header and the hole reopens.

    Even when enabled we take the **right-most** entry, never the
    left-most: every proxy in the chain appends the address of the host
    that connected to it, so the last entry is the only one the nearest
    trusted proxy actually vouches for. A client that prepends its own
    value (``X-Forwarded-For: 1.2.3.4``) therefore cannot move the key.
    """
    peer = request.client.host if request.client else "unknown"
    if not _trust_forwarded_for():
        return peer
    fwd = request.headers.get("x-forwarded-for")
    if not fwd:
        return peer
    candidate = _normalise_ip(fwd.rsplit(",", 1)[-1])
    return candidate or peer


def get_principal(authorization: str | None = Header(default=None)) -> Principal:
    # No login by default. A request that carries NO credentials is answered
    # as the operating system's user, read locally -- no network, no IdP, no
    # password. `MESH_AUTH_MODE=local` turns the opt-in hardening back on and
    # this returns None here, so the 401 below answers as it always did.
    #
    # The fallback covers ABSENT credentials only. A token that is present but
    # does not verify still fails closed below: a revoked, forged or expired
    # token must not be quietly upgraded into "whoever is logged in on this
    # machine", or revocation stops meaning anything.
    system = system_principal()
    if not authorization and system is not None:
        return system
    if not authorization:
        raise HTTPException(
            status_code=401,
            detail={
                "code": "MESH_E004",
                "message": t("errors.auth_header_missing"),
            },
        )
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=401,
            detail={
                "code": "MESH_E004",
                "message": t("errors.bearer_required"),
            },
        )
    try:
        # Pass the store explicitly so the disabled/deleted-account check
        # is impossible to forget on the hot path.
        return verify_token(token, store=_user_store)
    except MeshSilosError as e:
        raise HTTPException(status_code=e.http_status, detail={"code": e.code, "message": e.message})


# ---------------------------------------------------------------------------
# URI validation.
# ---------------------------------------------------------------------------

_URI_SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.\-]*):", re.IGNORECASE)

# v0.7.9: derived from the connector registry instead of hand-written.
#
# The previous literal had drifted in both directions. It accepted
# ``postgres``, ``postgresql``, ``mysql``, ``mssql`` and ``oracle`` —
# schemes no connector implements, so those URIs passed validation and
# then failed at open time with a confusing error. And it rejected the
# eleven schemes that *do* work, including ``sqlalchemy+postgresql``,
# ``jsonl``, ``pq`` and ``xlsx+file``.
#
# An allow-list that duplicates a registry is a second source of truth
# that will drift again. This one is computed.
def _known_schemes() -> frozenset[str]:
    try:
        from mesh_silos.connectors import registered_schemes

        schemes = set(registered_schemes())
    except Exception:  # pragma: no cover - registry always imports
        schemes = set()
    if schemes:
        return frozenset(schemes)
    # Fail closed on an empty registry: better to reject than to accept
    # a URI nothing can open.
    return frozenset({"csv", "tsv", "json", "parquet", "sqlite",
                      "file+csv", "xlsx", "excel"})


_ALLOWED_SCHEMES = _known_schemes()
_SAFE_SCHEME_PATH = re.compile(r"^([a-z][a-z0-9+.\-]*):(.*)$", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Which registered schemes carry a local file.
#
# This used to be a hand-written set of eight scheme literals —
# ``{"csv", "tsv", "json", "parquet", "sqlite", "file+csv", "xlsx",
# "excel"}`` — held in a second list that duplicated the connector
# registry and drifted from it. Every scheme it forgot was an unchecked
# local read: ``file+json:``, ``jsonl:``, ``ndjson:``, ``file+parquet:``,
# ``pq:``, ``xlsx+file:`` and ``sqlalchemy:sqlite:///`` each answered
# ``201`` with the parsed contents of a file outside the data root.
#
# The decision is now derived from the registry itself. For a scheme we
# ask the registry which factory handles it
# (:func:`mesh_silos.connectors.registry.register` stores the factory, and a
# factory knows the module that registered it) and classify by module:
#
#   ``remote``  a warehouse connector (Snowflake / BigQuery / Databricks).
#              Its remainder is a DSN, not a filesystem path, so it is
#              returned verbatim — that is the whole of the exemption.
#              It is **not** exempt from the data root: a remote DSN can
#              still name a local file in its query string
#              (``bigquery://proj?credentials_path=...``,
#              ``snowflake://u@a/db/s?private_key_path=...``), and the
#              connector really does read it — see
#              :func:`_remote_local_files`.
#   ``dsn``     a SQLAlchemy connector. The remainder is itself a URL, so
#              its *database* component is checked rather than the whole
#              string — that is the difference between
#              ``sqlalchemy:sqlite:///C:\data\x.db`` (a local file) and
#              ``sqlalchemy+postgresql://user@host/db`` (a server).
#              Because a DSN is the one branch that reaches the driver
#              verbatim, the database component is also rewritten to the
#              path that was checked (see :func:`_rewrite_dsn_database`)
#              — otherwise the boundary can clear ``<root>\x.db`` while
#              ``sqlite3`` opens ``.\x.db`` from the process CWD.
#   ``path``    everything else: the remainder is a filesystem path.
#
# The default is ``path``. A connector registered tomorrow, from a module
# nobody has classified, is a path scheme and inherits the check with no
# edit here. To be exempt a scheme must be positively declared remote in
# ``_REMOTE_DSN_MODULES``, and
# ``tests/integration/test_data_root_boundary.py`` fails if that
# declaration and the registry stop agreeing.
# ---------------------------------------------------------------------------

#: Modules whose factories address a remote server, so their URI remainder
#: is a DSN rather than a path. Declaring a module here exempts its
#: *remainder* from being read as a filesystem path — nothing else. A
#: remote module must publish ``LOCAL_FILE_PARAMS`` (a scheme -> query
#: parameter mapping) naming every parameter it reads as a local file,
#: and those files are then checked like any other.
_REMOTE_DSN_MODULES = frozenset(
    {"mesh_silos.connectors.cloud", "mesh_silos.connectors.mongo_connector"}
)

#: Modules whose factories take a DSN that may embed a local file
#: (SQLAlchemy). Checked through :func:`_dsn_database`.
_DSN_MODULES = frozenset({"mesh_silos.connectors.sqlalchemy_connector"})

#: SQLAlchemy drivers whose database component is a local file. Matched
#: against the driver half of ``driver+dialect`` (``sqlite+pysqlite`` ->
#: ``sqlite``). A new file-backed driver belongs here; anything not
#: listed falls back to the authority test in :func:`_dsn_database`.
_FILE_BACKED_DRIVERS = frozenset({"sqlite"})

#: ``sqlite://C:/data/x.db`` — a bare drive letter is a path, not a host.
_DRIVE_HOST_RE = re.compile(r"^[A-Za-z]:$")


def _connector_factories() -> dict[str, Callable[[str, str], Any]]:
    """``scheme -> factory``, read out of the connector registry.

    ``registered_schemes()`` is the registry's public view and is what
    :func:`_known_schemes` allow-lists; this is the same module's own
    mapping from scheme to factory, which is the only thing that knows
    *what a scheme opens*. Both come from
    ``mesh_silos.connectors.registry`` — there is no second list in this
    module for them to fall out of step with.
    """
    from mesh_silos.connectors import registry as connector_registry

    factories = getattr(connector_registry, "_REGISTRY", None)
    return dict(factories) if isinstance(factories, dict) else {}


def _scheme_family(scheme: str) -> str:
    """Collapse a driver-augmented SQLAlchemy scheme to ``sqlalchemy``.

    The connector's own docstring and the CLI both accept
    ``sqlalchemy+mysql+pymysql://`` and ``sqlalchemy+postgresql+psycopg://``
    (``registry.open_silo`` routes any ``sqlalchemy+…`` to the generic
    factory). The HTTP allow-list and the data-root classifier looked up
    only the exact registry key, so the API answered **400** for a URI the
    CLI accepted and the connector documented. Both now resolve through
    here, so the three spellings behave identically — and, because
    ``_scheme_kind`` uses this too, a driver-augmented DSN is classified
    ``dsn`` (its local files still checked) instead of falling through to
    the ``path`` default, which would have treated the whole DSN as a
    filename.

    v0.8.68: **an exact registration wins**, which is the precedence
    ``registry.open_silo`` already uses (exact key first, prefix fallback
    second). Without this clause every ``sqlalchemy+…`` scheme collapsed to
    the generic factory, so ``sqlalchemy+duckdb`` — now a native connector
    that takes a **file path** — was classified ``dsn`` and skipped the
    data-root check its factory actually needs. One precedence rule, in the
    two places that resolve a scheme, is the whole point.
    """
    if scheme in _connector_factories():
        return scheme
    if scheme.startswith("sqlalchemy+") and "sqlalchemy" in _connector_factories():
        return "sqlalchemy"
    return scheme


def _scheme_allowed(scheme: str) -> bool:
    """Whether this install can open ``scheme``.

    The registry keys, plus the ``sqlalchemy+<dialect>[+<driver>]`` family,
    which is one connector with a caller-chosen dialect rather than one
    scheme per database.
    """
    return scheme in _allowed_schemes() or _scheme_family(scheme) != scheme


def _scheme_kind(scheme: str) -> str:
    """``"remote"``, ``"dsn"`` or ``"path"`` for a registered scheme.

    Unknown scheme, unknown factory or an unreadable registry all answer
    ``"path"``: the safe answer, because it puts the scheme *inside* the
    data-root boundary.
    """
    factory = _connector_factories().get(_scheme_family(scheme))
    if factory is None:
        return "path"
    module = getattr(factory, "__module__", "") or ""
    if module in _REMOTE_DSN_MODULES:
        return "remote"
    if module in _DSN_MODULES:
        return "dsn"
    return "path"


def _remote_dsn_schemes() -> frozenset[str]:
    """The registered schemes the data-root check does not apply to."""
    return frozenset(s for s in _allowed_schemes() if _scheme_kind(s) == "remote")


#: Attribute a remote module publishes: ``{scheme: (param, ...)}`` for the
#: query parameters that connector reads as *local files*.
_LOCAL_FILE_PARAMS_ATTR = "LOCAL_FILE_PARAMS"

#: Attribute a ``dsn`` module publishes alongside its declaration: the union
#: of every name in it, used for a dialect the table does not list. The bare
#: ``sqlalchemy:`` scheme lets the caller choose the dialect, so "dialect not
#: in the table" cannot mean "reads no local file" — that is the assumption
#: the declaration exists to stop making.
_LOCAL_FILE_PARAMS_UNION_ATTR = "TLS_LOCAL_FILE_PARAMS"


def _declared_file_params(scheme: str) -> tuple[Any, dict[str, Any]] | None:
    """``(module, declaration)`` published by ``scheme``'s factory module."""
    factory = _connector_factories().get(_scheme_family(scheme))
    if factory is None:
        return None
    module = sys.modules.get(getattr(factory, "__module__", "") or "")
    if module is None:
        return None
    declared = getattr(module, _LOCAL_FILE_PARAMS_ATTR, None)
    return (module, declared) if isinstance(declared, dict) else None


def _remote_local_files(scheme: str, uri: str) -> list[tuple[str, str]]:
    """``(param, path)`` for every local file a remote DSN would read.

    A warehouse DSN has no local file *in its remainder* — that is what
    makes it ``remote``. Its query string can still name one, and the
    connector really does read it: ``BigQueryConnector._open`` hands
    ``credentials_path`` to ``from_service_account_file`` and
    ``SnowflakeConnector._open`` hands ``private_key_path`` to the driver
    as ``private_key_file``. Treating "remote" as "no local file" was
    what let ``bigquery://proj?credentials_path=C:\\...`` name a file
    outside the data root.

    The list comes from the connector module that does the reading
    (``cloud.LOCAL_FILE_PARAMS``), not from a list here, so the code
    that opens the file and the code that governs it cannot drift. A
    remote module that publishes no declaration gets ``()`` — which is
    why the declaration is mandatory in review rather than optional in
    practice; ``tests/integration/test_cloud_local_path_boundary.py``
    fails if ``cloud.py`` reads a parameter it does not declare.
    """
    names = _remote_local_file_params(scheme)
    if not names:
        return []
    query = parse_qs(urlsplit(uri).query or "")
    out: list[tuple[str, str]] = []
    for name in names:
        for value in query.get(name, []):
            if value:
                out.append((name, value))
    return out


def _remote_local_file_params(scheme: str) -> tuple[str, ...]:
    """Query parameters ``scheme``'s factory reads as local files."""
    published = _declared_file_params(scheme)
    if published is None:
        return ()
    _module, declared = published
    return tuple(declared.get(scheme) or ())


def _dsn_dialect(inner: str) -> str:
    """The dialect half of a SQLAlchemy DSN (``postgresql+psycopg2`` ->
    ``postgresql``), or ``""`` when there is no DSN to read."""
    if "://" not in inner:
        return ""
    return urlsplit(inner).scheme.split("+", 1)[0].lower()


def _dsn_local_file_params(scheme: str, inner: str) -> tuple[str, ...]:
    """Query parameters the driver behind ``inner`` reads as local files.

    The declaration is keyed by *dialect* rather than by registered scheme
    (``sqlalchemy_connector.LOCAL_FILE_PARAMS``), because the registered
    ``sqlalchemy:`` scheme takes the dialect from the DSN remainder:
    ``sqlalchemy:redshift://...``. Keying it any other way would let the
    caller choose a dialect and so choose what the boundary checks.

    A dialect the declaration does not list gets the module's union. The
    ``sqlalchemy:`` scheme accepts any dialect SQLAlchemy knows, and the
    drivers behind them are not all installed here, so "not in the table"
    is not evidence that no local file is read — it is only evidence that
    nobody has written the entry down yet, and treating that as a clean
    bill of health is the hole this closes.
    """
    published = _declared_file_params(scheme)
    if published is None:
        return ()
    module, declared = published
    dialect = _dsn_dialect(inner)
    if dialect in declared:
        return tuple(declared[dialect] or ())
    union = getattr(module, _LOCAL_FILE_PARAMS_UNION_ATTR, None)
    return tuple(union) if isinstance(union, (tuple, list)) else ()


def _dsn_local_files(scheme: str, inner: str) -> list[tuple[str, str]]:
    """``(param, path)`` for every local file a DSN's query string names.

    A remote DSN's *database* is a server, so :func:`_dsn_database` returns
    ``None`` and nothing is left to check — but SQLAlchemy copies the whole
    query string into the driver's ``connect()`` unexamined, so the query
    string is where this DSN names a local file. Same reasoning as
    :func:`_remote_local_files`, one layer down.
    """
    names = _dsn_local_file_params(scheme, inner)
    if not names:
        return []
    query = parse_qs(urlsplit(inner).query or "")
    lowered = {name.lower() for name in names}
    out: list[tuple[str, str]] = []
    for name in sorted(query):
        if name.lower() not in lowered:
            continue
        for value in query[name]:
            if value:
                out.append((name, value))
    return out


def _rewrite_query_values(remainder: str, replacements: dict[tuple[str, str], str]) -> str:
    """``remainder`` with the named ``(param, value)`` pairs replaced.

    Only the query string changes, and only for a parameter that named
    a local file — the authority, the path component and the fragment
    are copied through. The point is the same as
    :func:`_rewrite_dsn_database`: the file the boundary cleared must be
    the file the connector opens, and a connector resolves a *relative*
    parameter against its own CWD, not against the data root.
    """
    head, sep, tail = remainder.partition("?")
    if not sep:
        return remainder
    body, frag_sep, frag = tail.partition("#")
    pairs = parse_qsl(body, keep_blank_values=True)
    if not any((k, v) in replacements for k, v in pairs):
        return remainder
    rebuilt = urlencode([(k, replacements.get((k, v), v)) for k, v in pairs])
    return head + "?" + rebuilt + (frag_sep + frag if frag_sep else "")


def _allowed_schemes() -> frozenset[str]:
    """Schemes this install can open, resolved against the live registry.

    :data:`_ALLOWED_SCHEMES` is the snapshot taken at import. It stays as
    the fast path and as the fallback for a registry that failed to
    load, but membership is answered here so a connector registered after
    the app was imported is accepted — and, because :func:`_scheme_kind`
    reads the same live registry, it lands *inside* the data-root
    boundary with no edit to this module.
    """
    live = set(_connector_factories())
    return frozenset(live) if live else _ALLOWED_SCHEMES


def _decoded_forms(text: str, rounds: int = 4) -> list[str]:
    """``text`` plus every percent-decoding of it, until it settles.

    Whether a given connector decodes a URI is the connector's business,
    so the boundary does not assume: checking each layer closes
    ``%2e%2e%2f`` and its double-encoded twin without needing to know
    which of the two a particular connector would honour.
    """
    forms = [text]
    current = text
    for _ in range(rounds):
        decoded = unquote(current)
        if decoded == current:
            break
        forms.append(decoded)
        current = decoded
    return forms


def _file_uri_text(text: str) -> str:
    """The path inside a ``file:`` URI, else ``text`` unchanged.

    Mirrors ``mesh_silos.connectors._scheme.strip_scheme`` — including its
    Windows leading-slash rule — so this checks the path the connector
    will actually open rather than a different one that happens to look
    similar.

    Both spellings are unwrapped: ``file:///C:/x`` and the authority-less
    ``file:C:/x`` that SQLite and every URI library accepts. ``file:`` is
    a marker, never part of a filename, and ``Path("file:C:/x")`` is
    *relative* on Windows — joined onto the data root it passed the
    containment test while the connector opened something else.
    """
    if "://" in text:
        head, _, rest = text.partition("://")
        if head.lower() != "file":
            return text
        if os.name == "nt" and rest.startswith("/"):
            rest = rest[1:]
        return rest
    return text[5:] if text[:5].lower() == "file:" else text


def _path_forms(text: str) -> list[str]:
    """Every string a connector could plausibly turn into a path."""
    forms: list[str] = []
    seen: set[str] = set()
    for variant in _decoded_forms(text):
        for candidate in (variant, _file_uri_text(variant)):
            if candidate and candidate not in seen:
                seen.add(candidate)
                forms.append(candidate)
    return forms


def _outside_root(uri: str) -> MeshSilosError:
    """The typed refusal: ``MESH_E001`` / HTTP 400, naming the root.

    v0.6.3 audit finding F7: the message must not enumerate the allowed
    roots — that hands an authenticated caller the server's filesystem
    layout. It is scrubbed again at the HTTP boundary by
    :func:`_redact_paths`.
    """
    return MeshSilosError(
        "MESH_E001",
        f"Path outside the configured data root(s): {uri!r}",
        http_status=400,
    )


def _require_within_root(uri: str, text: str, roots: list[Path]) -> Path:
    """Resolve ``text`` and refuse it if any reading of it escapes.

    Every form in :func:`_path_forms` is resolved *before* the
    containment test, so ``..``, a symlink pointing out of the root, a
    ``file://`` URI and a percent-encoded spelling of the same escape are
    all caught by one comparison. Returns the resolved form of ``text``
    itself (the first one), which the caller rewrites the URI to.
    """
    if "\x00" in text:
        raise _outside_root(uri)
    resolved: Path | None = None
    for form in _path_forms(text):
        p = Path(form)
        # ``is_absolute`` covers POSIX and Windows drive/UNC forms; the
        # second clause catches ``C:relative``, which is drive-relative
        # on Windows and would otherwise be joined onto the root.
        if p.is_absolute() or (len(form) > 1 and form[1] == ":"):
            candidate = p.resolve()
        else:
            candidate = (roots[0] / form).resolve()
        if not _is_within(candidate, roots):
            raise _outside_root(uri)
        if resolved is None:
            resolved = candidate
    return resolved if resolved is not None else Path(text)


#: SQLAlchemy query-string spellings that switch a flag on. SQLite reads
#: ``?uri=true`` as "parse the database component as a URI filename".
_SQLITE_TRUE = frozenset({"1", "true", "yes", "on"})


def _sqlite_filename(database: str, query: str) -> str:
    """The filename ``sqlite3.connect`` will actually be handed.

    Two translations, both of which used to be skipped and both of which
    made the check test a name the driver never opens:

    * SQLAlchemy treats the URL's leading slash as an *empty authority*
      separator, not as part of the filename: ``sqlite:///file:C:/x``
      parses to the database ``file:C:/x``. That is a string rule, not
      a Windows one — ``sqlite:////x`` is how a caller spells a real
      POSIX absolute path, and it keeps its slash here.
    * With ``?uri=true`` SQLite then reads a leading ``file:`` as a URI
      marker and opens what follows, so ``file:C:\\secrets\\id.json``
      opens ``C:\\secrets\\id.json``. ``Path("file:C:/...")`` is
      *relative* on Windows, so the unstripped string was joined onto
      the data root and passed the containment test.

    Without the flag SQLite takes the string literally and ``file:`` is
    part of the filename; the DSN rewrite then makes the path that was
    checked the path that is opened.
    """
    if database[:1] == "/":
        database = database[1:]
    if not any(v.strip().lower() in _SQLITE_TRUE for v in parse_qs(query or "").get("uri", [])):
        return database
    if database[:5].lower() != "file:":
        return database
    rest = database[5:]
    if rest[:2] == "//":
        rest = rest[2:]
        slash = rest.find("/")
        rest = rest[slash:] if slash >= 0 else ""
    return rest


def _dsn_database(inner: str) -> str | None:
    """The local file a SQLAlchemy DSN points at, or ``None`` if remote.

    ``inner`` is the DSN with the ``sqlalchemy:`` / ``sqlalchemy+``
    wrapper already removed — the same string
    ``SQLAlchemyConnector`` hands to :func:`sqlalchemy.create_engine`.

    ``None`` means "this DSN names a server": it carries a real
    authority, so no local file is involved and no data root applies.
    Everything else is a path and is returned for checking — and it is
    the path the driver will *open*, which is why the SQLAlchemy URL
    rules are applied first (see :func:`_sqlite_filename`).
    """
    inner = inner.strip()
    if "://" not in inner:
        # A bare path handed to a SQLAlchemy factory. It will fail on
        # the missing dialect, but check it anyway: fail closed.
        return inner
    split = urlsplit(inner)
    driver = split.scheme.split("+", 1)[0].lower()
    host = split.netloc.rpartition("@")[2]
    if driver in _FILE_BACKED_DRIVERS:
        # A file-backed driver opens a local file whatever the authority
        # claims to be: ``sqlite://C:/data/x.db`` carries a drive letter,
        # not a host.
        path = host + split.path if _DRIVE_HOST_RE.match(host) else split.path
        path = _sqlite_filename(path, split.query)
    elif not host or _DRIVE_HOST_RE.match(host):
        # No authority at all (``sqlite:///db``, ``postgresql:///db``)
        # means a local socket or file, not a server.
        path = split.path
    else:
        return None
    # SQLAlchemy drops the leading slash of a file URL on Windows (the
    # ``sqlite:///C:/...`` form); on POSIX it is a real absolute path.
    if os.name == "nt" and path.startswith("/"):
        path = path[1:]
    return path


def _rewrite_dsn_database(inner: str, database: Path) -> str:
    """``inner`` with its database component set to ``database``.

    A ``dsn`` URI is the one branch that reaches the driver verbatim:
    ``_validate_uri`` returns it untouched, so a relative database was
    joined onto the data root for the check while ``sqlite3`` resolved
    it against the process CWD — two different files, and the one that
    was opened was never checked. Rewriting makes the path that was
    checked the path that is opened, which is what the ``path`` branch
    already does.

    Only the path component changes: the driver prefix, the authority,
    the query string (``?mode=ro``, ``?uri=true`` and friends are the
    driver's business) and the fragment are preserved byte for byte. A
    remote DSN never reaches here — :func:`_dsn_database` returns
    ``None`` for it.
    """
    target = "/" + str(database).replace("\\", "/")
    if "://" not in inner:
        return target
    split = urlsplit(inner)
    try:
        start = inner.index(split.path, inner.index("://") + 3)
    except ValueError:  # pragma: no cover - path always follows the authority
        return inner
    return inner[:start] + target + inner[start + len(split.path):]


# Path resolution — the data roots, the output directory and the installation
# root — lives in :mod:`mesh_silos.backend.artefacts`. It is the one block in this
# module that depends on nothing else here, and it is what the CLI, the API and
# the tools have to agree about, so it is a module rather than four functions
# buried in the largest file in the tree. Imported at the top under the private
# names the rest of this module already uses, so the move is not also a rename.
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

    Returns ``(scheme, remainder)``. Raises :class:`MeshSilosError`
    ``MESH_E001`` (HTTP 400) on:

    * unknown scheme (not in :data:`_ALLOWED_SCHEMES`);
    * a local path that escapes every configured data root after
      :meth:`pathlib.Path.resolve` — including a local file named in a
      warehouse DSN's query string (``?credentials_path=``).

    Which schemes get the second check is *not* decided here: it comes
    from :func:`_scheme_kind`, which reads the connector registry, so a
    newly registered scheme is inside the boundary by default.

    ``root`` (when passed) narrows the allowed set to that single
    directory — used by tests. Otherwise the roots come from
    :func:`_data_roots`.

    Local paths may be absolute or relative to the first data root.
    Absolute paths are accepted on both POSIX (``/srv/...``) and
    Windows (``C:\\data\\...``, ``\\\\server\\share\\...``); they simply
    must resolve inside a configured root. A ``path`` scheme is rewritten
    to that resolved absolute form, so a relative in-root URI keeps
    working whichever alias the caller typed (``jsonl:``,
    ``file+json:``, ``pq:``…). A ``dsn`` scheme is returned verbatim
    except that a *file-backed* database component is rewritten to the
    path that was checked (see :func:`_rewrite_dsn_database`); a remote
    DSN is SQLAlchemy's to parse and is untouched.
    """
    roots = [root.resolve()] if root is not None else _data_roots()
    m = _URI_SCHEME_RE.match(uri)
    if not m:
        raise MeshSilosError("MESH_E001", f"Invalid URI (no scheme): {uri!r}", http_status=400)
    scheme = m.group(1).lower()
    if not _scheme_allowed(scheme):
        raise MeshSilosError(
            "MESH_E001",
            f"Scheme {scheme!r} not allowed. Known: {sorted(_allowed_schemes())} "
            "(plus any sqlalchemy+<dialect>[+<driver>])",
            http_status=400,
        )
    rest = uri[m.end() :]
    kind = _scheme_kind(scheme)
    if kind == "remote":
        # The remainder is a DSN, not a filesystem path, so it is
        # returned verbatim — except for any local file its query string
        # names, which is checked against the same roots as a ``path``
        # scheme *and* rewritten to the path that was checked. A remote
        # scheme is not a licence to name a file.
        replacements: dict[tuple[str, str], str] = {}
        for _param, value in _remote_local_files(scheme, uri):
            replacements[(_param, value)] = str(
                _require_within_root(uri, value, roots)
            )
        if replacements:
            rest = _rewrite_query_values(rest, replacements)
        return scheme, rest
    if kind == "dsn":
        # The remainder alone is not a DSN — ``_URI_SCHEME_RE`` already
        # consumed ``sqlalchemy:`` / ``sqlalchemy+postgresql:``. Strip the
        # wrapper the way ``SQLAlchemyConnector`` does, so the string
        # parsed here is the one SQLAlchemy will parse.
        #
        # ``stripped`` is how many characters came off, and it is the only thing
        # needed to map a position in ``inner`` back to a position in ``rest`` —
        # see the rewrite below.
        inner = uri
        stripped = 0
        for prefix in ("sqlalchemy+", "sqlalchemy:"):
            if inner.lower().startswith(prefix):
                inner = inner[len(prefix) :]
                stripped = len(prefix)
                break
        database = _dsn_database(inner)
        if database is not None and database.strip():
            # Checked *and* rewritten: the DSN is returned verbatim
            # otherwise, so the path cleared here would not be the path
            # ``sqlite3`` opens.
            #
            # v0.8.64: the rewrite has to be expressed in terms of ``rest`` —
            # the text that follows the **outer** scheme — because
            # ``register_silo`` rebuilds the URI as ``f"{scheme}:{remainder}"``.
            #
            # This function strips a wrapper to reach the DSN SQLAlchemy parses,
            # and there are two shapes of it:
            #
            #   sqlalchemy+sqlite:///x   rest = "//x"         inner = "sqlite:///x"
            #   sqlalchemy:sqlite:///x   rest = "sqlite:///x" inner = "sqlite:///x"
            #
            # so ``rest`` is ``inner`` minus a fixed number of leading
            # characters, and that number is pure arithmetic on lengths already
            # known here: ``rest`` starts where the outer scheme's colon ends,
            # ``inner`` starts where the stripped prefix ends. Returning the
            # rewritten *inner* DSN directly was the bug; it produced
            # ``sqlalchemy+sqlite:sqlite:///x`` for the first shape and
            # ``sqlalchemy:///x`` for the second, neither of which is a URL, and
            # ``POST /api/silos`` answered "Could not parse SQLAlchemy URL from
            # given URL string". A SQLAlchemy silo whose database is a local file
            # could not be registered through the API at all — while working
            # from the CLI, which never calls this function.
            #
            # ``scheme`` and ``prefix`` are both this function's own, so the
            # arithmetic is closed: no assumption about the driver, the
            # authority or the query string is involved.
            rewritten = _rewrite_dsn_database(
                inner, _require_within_root(uri, database, roots)
            )
            offset = len(scheme) + 1 - stripped
            if 0 <= offset <= len(inner) and rewritten.startswith(inner[:offset]):
                return scheme, rewritten[offset:]
            # Unreachable for the two shapes above, which are the only ones the
            # prefix loop can produce. Failing closed rather than returning
            # ``rest`` untouched, because an un-rewritten remainder is the path
            # that was *checked* still not being the path that is *opened* — the
            # divergence this whole branch exists to close.
            raise MeshSilosError(
                "MESH_E001",
                f"Could not rewrite the database path in {uri!r}; refusing to "
                f"open a file other than the one that was checked.",
                http_status=400,
            )
        # No local file in the *database* component, so the check above had
        # nothing to do — but SQLAlchemy hands the query string to the driver
        # unexamined, and a TLS parameter in it names a local file on this
        # host. Governed by the connector's own declaration, and rewritten to
        # the path that was checked for the same reason the database is.
        replacements: dict[tuple[str, str], str] = {}
        for _param, value in _dsn_local_files(scheme, inner):
            replacements[(_param, value)] = str(
                _require_within_root(uri, value, roots)
            )
        if replacements:
            rest = _rewrite_query_values(rest, replacements)
        return scheme, rest
    # ``path``: the remainder is a filesystem path. Accept it absolute
    # as-is; otherwise treat it as relative to the first configured root.
    #
    # v0.8.68: the URI's authority slashes are **not** a path root. A URI carries
    # ``scheme://`` as syntax, so ``duckdb:///data/x.duckdb`` leaves
    # ``///data/x.duckdb`` here and ``x!duckdb:///x.duckdb`` leaves
    # ``///x.duckdb``. ``Path`` reads either as the start of something else — a
    # UNC share for the first, and for the second a rooted path that is not the
    # relative one the caller typed — so the boundary refused files the connector
    # opens happily `[M]`.
    #
    # Two normalisations, in this order, and both already exist elsewhere:
    # collapse the authority slashes to at most one (which is what every file
    # connector's ``strip_scheme`` does), then let ``_scheme.py`` drop a single
    # leading slash in front of a Windows drive, because ``///C:/x`` is a path
    # and not a share. Doing it here rather than in each connector is the only
    # place that works: this check *rewrites* the URI, so the path it cleared is
    # the path that gets opened.
    raw = rest.strip()
    while raw.startswith("//"):
        raw = raw[1:]
    raw = _fix_windows_leading_slashes(raw)
    if not raw:
        raise MeshSilosError("MESH_E001", f"Empty path in URI: {uri!r}", http_status=400)
    return scheme, str(_require_within_root(uri, raw, roots))


# ---------------------------------------------------------------------------
# Error handler.
# ---------------------------------------------------------------------------


# Absolute paths, Windows (drive + UNC) and POSIX, as they appear inside
# error messages. v0.6.3 audit finding F7: error text is attacker-visible
# and used to hand out ``C:\Users\<operator>\...`` — the data root, the OS
# account name and the install layout.
_ABS_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\)[^\s'\"<>|]*"  # C:\... or \\server\share\...
    r"|(?<![\w.])/(?:[\w.\-]+/)+[\w.\-]*"  # /etc/passwd, /var/lib/...
)


def _redact_paths(message: str) -> str:
    """Strip server filesystem layout out of a client-visible message.

    Only the *shape* of the path is removed, never the sentence around
    it, so an operator reading the log (which keeps the original) still
    has context while a client cannot enumerate the filesystem.
    """
    return _ABS_PATH_RE.sub("<path redacted>", message)


@app.exception_handler(MeshSilosError)
async def _silos_error_handler(_request: Request, exc: MeshSilosError) -> JSONResponse:
    details = {k: _redact_paths(str(v)) for k, v in (exc.details or {}).items()}
    headers: dict[str, str] = {}
    # RFC 6585: a 429 SHOULD carry ``Retry-After``. The write-rate-limit
    # middleware sets it (see ``WriteRateLimitMiddleware``), but the
    # ``/auth/token`` limiter raises a plain ``MeshSilosError`` and answered
    # with the body field only, so the two 429 surfaces disagreed. The
    # header is derived here from the ``retry_after`` detail every
    # limiter already supplies, giving one contract for both -- and for
    # any future 429 that carries the detail.
    if exc.http_status == 429 and "retry_after" in details:
        try:
            headers["Retry-After"] = str(max(1, int(float(details["retry_after"]))))
        except (TypeError, ValueError):
            pass  # unparseable value: keep the body field, drop the header
    return JSONResponse(
        status_code=exc.http_status,
        content={
            "code": exc.code,
            "message": _redact_paths(exc.message),
            "details": details,
        },
        headers=headers or None,
    )


@app.exception_handler(Exception)
async def _unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Never let a traceback reach the client (v0.6.3 finding F7).

    FastAPI/Starlette already answers an unhandled exception with a bare
    500 when ``debug`` is off, but that answer is produced by
    ``ServerErrorMiddleware`` *after* our own handlers, and the raw
    exception is still re-raised into the ASGI server — which, under
    ``--reload`` or a development proxy, renders the traceback into the
    HTTP response. Registering the handler explicitly makes the
    contract ours: a generic 500 with a request id, and the traceback on
    the server log where an operator can reach it.

    ``$MESH_TRACEBACKS=1`` restores the raw behaviour for local
    debugging only; it is never the default.
    """
    if _env_flag("MESH_TRACEBACKS", False):
        raise exc
    logging.getLogger("silos.api").exception(
        "unhandled error on %s %s", request.method, request.url.path, exc_info=exc
    )
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "MESH_E500",
                "message": "Internal server error. The incident was logged server-side.",
            }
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
    """Build + air-gap posture, deliberately minimal (v0.6.3 finding F7).

    This endpoint stays **public** on purpose: ``ROLE_MATRIX`` declares
    it public, the launcher polls it before the frontend is up, and
    monitoring needs a route that answers before login. What changes is
    the payload — it used to publish ``python`` (an exact patch version
    and therefore a CVE-targeting hint) and ``platform`` for free. The
    two fields an operator actually needs are the build number and
    whether egress is closed; the interpreter build is ``pip``'s job,
    not an unauthenticated GET's.

    ``outbound_network_blocked`` now reports what the guard *is*, not
    what ``$MESH_ALLOW_NETWORK`` was set to.
    """
    return {
        "version": __version__,
        "outbound_network_blocked": air_gap_guard.air_gap_enforced(),
    }


@app.post("/api/auth/token", response_model=AuthResponse)
def auth_token(req: AuthRequest, request: Request) -> AuthResponse:
    ip = _client_ip(request)
    # Budget 1 — total volume. Every attempt costs an Argon2 verification,
    # so an unbounded flood is a cheap CPU DoS, but 60/min per identity is
    # far above anything a human produces.
    if not _auth_limiter.check(ip):
        raise _rate_limited_error(
            "Rate limit exceeded on /auth/token (too many requests)", _auth_limiter, ip
        )
    try:
        role = _user_store.authenticate(req.username, req.password)
    except MeshSilosError:
        # Budget 2 — failures only. Booking the slot *is* the decision:
        # once the failure budget is spent the attempt is refused with a
        # 429 before the password is ever checked, which also removes any
        # "how far into the bucket am I" timing signal. A successful
        # login below never touches this budget, so honest users cannot
        # lock themselves out.
        if not _auth_limiter.check(ip, bucket=RateLimiter.FAILURE):
            raise _rate_limited_error(
                "Rate limit exceeded on /auth/token (too many failed attempts)",
                _auth_limiter,
                ip,
                RateLimiter.FAILURE,
            )
        # Constant-time failure: never leak whether the user exists.
        raise
    token = issue_token(req.username, role)
    return AuthResponse(access_token=token, role=role, sub=req.username)


@app.get("/api/auth/users")
def list_users(_: Principal = Depends(get_principal)) -> list[dict]:
    require_role(_, "GET /auth/users")
    return _user_store.list_users()


@app.post("/api/auth/users", status_code=201)
def create_user(req: UserCreateRequest, _: Principal = Depends(get_principal)) -> dict:
    require_role(_, "POST /auth/users")
    _user_store.create_user(req.username, req.password, req.role)
    return {"username": req.username, "role": req.role}


@app.delete("/api/auth/users/{username}")
def disable_user(username: str, principal: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Disable an account. Steward-only.

    ``UserStore.disable_user`` used to be dead code — nothing reachable
    over HTTP could flip ``users.disabled``, so the only way to revoke a
    leaver's access was to let their token expire. This endpoint makes
    it reachable, and :func:`mesh_silos.backend.auth.verify_token` re-checks the
    store per request, so tokens issued before this call stop working on
    the very next request (they are not merely blocked at login).

    Refuses to disable the caller: locking yourself out of the only
    account that can undo it needs a second steward, not an API call.
    """
    require_role(principal, "DELETE /auth/users/{username}")
    if username == principal.sub:
        raise MeshSilosError("MESH_E005", t("errors.cannot_disable_own_account"), http_status=400)
    if not _user_store.get_user(username):
        raise MeshSilosError("MESH_E007", tp("errors.user_not_found", username=username), http_status=404)
    _user_store.disable_user(username)
    record_audit("user.disable", {"username": username, "by": principal.sub})
    return {"username": username, "disabled": True, "by": principal.sub}


@app.post("/api/auth/logout")
def logout(principal: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Revoke the token used to call this endpoint.

    Blacklists this token's ``jti`` until it would have expired anyway.
    Other sessions of the same user are untouched — use
    ``DELETE /auth/users/{username}`` to cut off an account entirely.
    Idempotent: logging out twice, or replaying a logout, is a no-op
    rather than an error, so a client can retry without bookkeeping.
    """
    revoke_jti(principal.jti, principal.expires_at)
    return {"ok": True, "sub": principal.sub}


@app.get("/api/overview")
def overview(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Project totals, plus the two verdict figures that must not be confused.

    ``promotion_counts`` is the **latest run** — the same set ``/api/pairs``
    serves and the Crosswalk, review queue and evidence map all display, so the
    numbers on those screens add up to these.

    ``promotion_counts_cumulative`` is every run this process has made. It is
    larger than the crosswalk whenever the project has been woven more than
    once, because each run re-scores the same columns; a pair compared on three
    runs is counted three times. This endpoint used to publish only the
    cumulative figure, under the name ``promotion_counts``, and the interface
    read it as "the project's pairs" — so Overview reported twice the pairs the
    Crosswalk listed, and "N pairs the orchestrator would not commit on"
    disagreed with the review queue one click away. Both figures are returned
    now, each named for its scope, with the run count so a reader can see why
    they differ.

    ``silos`` is a **summary** per silo, not the catalogue: the catalogue is
    what made this response megabytes. Measured at 3 000 tables it was 1 045 KB
    and 147 ms, for a dashboard that reads ``silos.length`` and
    ``total_columns`` — so a reader paid for every column name in the warehouse
    twice on first paint. The catalogue is ``GET /api/silos/{name}/assets``.
    """
    p = _state.project
    latest = p.latest_run_promotion_counts()
    cumulative = p.cumulative_promotion_counts()
    runs = p.runs_with_counts()
    last = p.latest_job()
    return {
        "name": p.name,
        "silos": [silo_summary(s) for s in p.silos],
        "total_columns": p.total_columns(),
        "total_rows": p.total_rows(),
        "last_run_at": p.last_run_at,
        "promotion_counts": latest,
        "promotion_counts_scope": "latest run — the crosswalk /api/pairs serves",
        "promotion_counts_cumulative": cumulative,
        "runs_counted": runs,
        "version": p.version,
        "compliance": _compliance_payload(p),
        "last_job": last.__dict__ if last else None,
    }


# Paging — the envelope, the page cap and the silo summary — lives in
# :mod:`mesh_silos.backend.paging`. Every list route here goes through it, which
# is the point: the routes had grown their own pagers one at a time and two of
# them then disagreed about what ``total`` meant.


@app.get("/api/silos")
def list_silos(
    q: str | None = None,
    sort: str = "name",
    offset: int = 0,
    limit: int = _DEFAULT_PAGE,
    _: Principal = Depends(get_principal),
) -> dict[str, Any]:
    """Registered silos, as summaries, in a paged envelope.

    This used to return the whole catalogue inline — every column of every
    table of every silo — which at 3 000 tables was a 1 044 KB response served
    in 17 ms. The bytes were the cost, not the milliseconds: the browser parsed
    a megabyte of JSON and held it, to render 50 rows. The catalogue now has
    its own paged route, ``/api/silos/{name}/assets``.

    Shape change, deliberately, rather than a second parallel route: a client
    that read the old body as a bare list must read ``items`` now, and the
    compiler-less JSON consumer finds out immediately instead of silently
    showing an empty warehouse. ``total`` is the silo count, which is small,
    but the envelope is the same one every other list route returns so a client
    has one shape to learn.
    """
    return paginate(
        [silo_summary(s) for s in _state.project.silos],
        q=q,
        offset=offset,
        limit=limit,
        searchable=lambda s: f"{s['name']} {s['uri']}",
        sort_key=lambda s: s["name"] or "",
    )


@app.get("/api/silos/{name}/assets")
def list_silo_assets(
    name: str,
    q: str | None = None,
    offset: int = 0,
    limit: int = _DEFAULT_PAGE,
    _: Principal = Depends(get_principal),
) -> dict[str, Any]:
    """One page of a silo's assets, each with its columns.

    The catalogue route the Silos screen needs and ``/api/silos`` no longer
    carries. Paging is over **assets**, not silos, because the size problem was
    never the number of silos — it is one silo holding thousands of tables — and
    paging over silos would have left the payload exactly as large.

    ``q`` matches the asset's qualified name, so a reader looking for one table
    types it instead of paging to it.
    """
    silo = next((s for s in _state.project.silos if s.get("name") == name), None)
    if silo is None:
        raise MeshSilosError("MESH_E007", tp("errors.silo_not_registered", name=name), http_status=404)
    page = paginate(
        list(silo.get("assets") or []),
        q=q,
        offset=offset,
        limit=limit,
        searchable=lambda a: " ".join(
            str(part) for part in (a.get("schema"), a.get("name"), a.get("kind")) if part
        ),
        sort_key=lambda a: (a.get("schema") or "", a.get("name") or ""),
    )
    # The catalogue's own caveat travels with the catalogue, at the envelope
    # level rather than on every item: the list of what could not be read is one
    # silo-level fact, and repeating it on each asset would multiply it by the
    # page size for no reader's benefit.
    page["unreadable"] = list(silo.get("unreadable") or [])
    page["unreadable_count"] = int(silo.get("unreadable_count") or 0)
    return page


@app.post("/api/silos", status_code=201)
def register_silo(req: SiloRegisterRequest, _: Principal = Depends(get_principal)) -> dict[str, Any]:
    require_role(_, "POST /silos")
    scheme, remainder = _validate_uri(req.uri)
    # _validate_uri rewrites local paths to absolute; rebuild the URI.
    final_uri = f"{scheme}:{remainder}"
    conn = None
    diagnostics: dict[str, Any] = {}
    try:
        conn = open_silo(final_uri, name=req.name)
        # assets() was called outside this try and raised straight through
        # to the generic 500 handler: a malformed file (a truncated SQLite
        # database raises sqlite3.DatabaseError) answered an authenticated
        # caller with an unhandled server error. Opening and reading are one
        # step here, and both failures are the caller's bad URI, so both
        # answer 400 with the same typed code.
        assets = [a.to_dict() for a in conn.assets()]
        # Read **before** ``close()``, and through ``getattr`` because a file
        # connector has no catalogue to report on and must not be made to grow
        # a no-op method to satisfy this route. A relational connector that
        # could not read part of its catalogue answers here with the entries
        # that would otherwise have vanished.
        reporter = getattr(conn, "diagnostics", None)
        if callable(reporter):
            diagnostics = dict(reporter() or {})
    except (Exception, SystemExit) as e:
        # SystemExit is caught deliberately: the optional-dependency
        # connectors (pyarrow, sqlalchemy, snowflake) raise it on import,
        # and it is a BaseException, so ``except Exception`` let it escape
        # the request entirely.
        raise MeshSilosError("MESH_E001", tp("errors.connector_uri_invalid", error=e), http_status=400)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001 - close must not mask the result
                pass
    _state.project.register_silo(final_uri, req.name, assets, diagnostics)
    record_audit("silo.register", {"name": req.name, "uri": final_uri, "scheme": scheme})
    return {
        "name": req.name,
        "uri": final_uri,
        "assets": assets,
        "unreadable": diagnostics.get("unreadable") or [],
        "unreadable_count": int(diagnostics.get("unreadable_count") or 0),
    }


@app.delete("/api/silos/{name}", status_code=204)
def remove_silo(name: str, _: Principal = Depends(get_principal)) -> None:
    require_role(_, "DELETE /silos/{name}")
    proj = _state.project
    proj.silos = [s for s in proj.silos if s["name"] != name]
    record_audit("silo.remove", {"name": name})


def _pair_key_of(raw: dict[str, Any]) -> str:
    """The crosswalk's stable identity for a pair, in the frontend's format.

    ``silo[.schema].asset.column<->…`` — the same string the review queue and
    the evidence map build client-side and post back. Written out here rather
    than shared, because this is the wire contract between two languages and a
    helper neither side owns would hide it.

    ``schema`` is included only when the pair has one, so the key for a
    namespace-less source (CSV, SQLite) is byte-identical to before this
    change and existing overrides keep matching.
    """

    def side(ref: dict[str, Any]) -> str:
        return ".".join(
            part
            for part in (
                ref.get("silo", ""),
                ref.get("schema", ""),
                ref.get("asset", ""),
                ref.get("column", ""),
            )
            if part
        )

    return f"{side(raw.get('left') or {})}<->{side(raw.get('right') or {})}"


def _direction_overrides_path() -> Path | None:
    """Where hand-set match directions live: beside the weave, not inside it.

    ``weave.json`` is rewritten by every weave, so an override cannot live
    there or the next run would erase it. It lives beside it instead, in
    ``pair_directions.json`` keyed by ``pair_key`` — the same directory the
    artefacts API lists, so an operator can see it and back it up.
    """
    path = _state.project.candidates_json_path
    if not path:
        return None
    return Path(path).parent / "pair_directions.json"


def _load_direction_overrides() -> dict[str, dict[str, Any]]:
    path = _direction_overrides_path()
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_direction_overrides(overrides: dict[str, dict[str, Any]]) -> None:
    path = _direction_overrides_path()
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(overrides, indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def _with_direction(raw: dict[str, Any], overrides: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Merge a hand-set direction over the inferred one, and label the source.

    ``direction_source`` is ``"manual"`` when a reviewer overrode it and
    ``"inferred"`` otherwise, so the interface can show which value a human
    owns. The item is returned *copied* — a caller must not be able to mutate
    the loaded override map by editing a response object.
    """
    override = overrides.get(_pair_key_of(raw))
    if override and override.get("direction"):
        return {**raw, "direction": override["direction"], "direction_source": "manual"}
    return {**raw, "direction_source": "inferred"}


@app.get("/api/pairs")
def pairs(
    promotion: str | None = None,
    silo: str | None = None,
    offset: int = 0,
    limit: int = 100,
    search: str | None = None,
    _: Principal = Depends(get_principal),
) -> dict[str, Any]:
    """Return a page of candidate pairs, plus the facets needed to read it.

    Query parameters:
      * ``promotion`` — optional filter (``MATCH``, ``NO``, …). Accepts a
        comma-separated set, e.g. ``promotion=MATCH,CANDIDATE_LIKELY,NO``,
        because the review queue's unit of work is "everything a human still
        has to look at" and that is three promotions, not one. Requesting
        them one at a time and concatenating the results would reintroduce
        the paging arithmetic this endpoint exists to remove.
      * ``silo`` — optional filter; matches a pair whose **either** side is
        that silo. Applied here rather than in the browser because a
        client-side filter over one page silently reports "no results" for a
        silo whose rows are on another page. It was doing exactly that.
      * ``offset`` / ``limit`` — pagination (cap ``limit`` at 1000).
      * ``search`` — substring match against either side's
        ``silo.asset.column`` (case-insensitive).

    The response carries three things the interface needs and used to
    approximate badly:

      * ``total`` — matches **after every filter**, so the pager is real.
      * ``facets`` — `{promotion: {value: count}, silo: {value: count}}` over
        the set narrowed only by ``search``. Deliberately **not** narrowed by
        ``promotion`` or ``silo``: a facet that collapses to zero as soon as
        you pick it cannot tell you what else is available, which is the only
        reason to show a facet. This is the standard faceted-search rule and
        the reason the counts here will not equal ``total`` when a filter is
        active.
      * ``matched`` — matches before pagination, so a caller can say "showing
        20 of 361" without arithmetic on `offset`.

    v0.8.61. The interface used to compute its own counts from the page it had
    already fetched and label them "on this page" next to a badge reading the
    global total. The two numbers described different sets and were one line
    apart, so the panel read as contradictory. The counts now come from here.
    """
    limit = max(1, min(int(limit), 1000))
    offset = max(0, int(offset))
    wanted: set[str] = {
        part.strip() for part in (promotion or "").split(",") if part.strip()
    }
    path = _state.project.candidates_json_path
    empty = {
        "items": [],
        "total": 0,
        "matched": 0,
        "offset": offset,
        "limit": limit,
        "facets": {"promotion": {}, "silo": {}},
    }
    if not path or not path.exists():
        return empty

    payload = json.loads(path.read_text(encoding="utf-8"))
    search_norm = (search or "").strip().lower()

    # One pass, three accumulators. `by_promotion` is a dict in the file, so
    # iterating its values and then sorting the result is what makes the page
    # order stable between requests — without the sort the order is whatever
    # the writer happened to emit, which is stable in practice and not
    # guaranteed by anything.
    search_matched: list[dict[str, Any]] = []
    facet_promotion: dict[str, int] = {}
    facet_silo: dict[str, int] = {}
    for promo_pairs in payload.get("by_promotion", {}).values():
        for raw in promo_pairs:
            if search_norm and search_norm not in json.dumps(raw).lower():
                continue
            search_matched.append(raw)
            key = str(raw.get("promotion", ""))
            facet_promotion[key] = facet_promotion.get(key, 0) + 1
            for side in ("left", "right"):
                name = str((raw.get(side) or {}).get("silo", ""))
                if name:
                    facet_silo[name] = facet_silo.get(name, 0) + 1

    def _keep(raw: dict[str, Any]) -> bool:
        if wanted and raw.get("promotion") not in wanted:
            return False
        if silo and silo not in (
            (raw.get("left") or {}).get("silo"),
            (raw.get("right") or {}).get("silo"),
        ):
            return False
        return True

    search_matched.sort(
        key=lambda r: (
            str(r.get("promotion", "")),
            -float(r.get("best_score") or 0.0),
            str(r.get("left", {}).get("silo", "")),
            str(r.get("left", {}).get("column", "")),
            str(r.get("right", {}).get("silo", "")),
            str(r.get("right", {}).get("column", "")),
        )
    )
    matched = [raw for raw in search_matched if _keep(raw)]
    overrides = _load_direction_overrides()
    return {
        "items": [_with_direction(raw, overrides) for raw in matched[offset : offset + limit]],
        "total": len(matched),
        "matched": len(search_matched),
        "offset": offset,
        "limit": limit,
        "facets": {
            "promotion": dict(sorted(facet_promotion.items())),
            "silo": dict(sorted(facet_silo.items())),
        },
    }


@app.get("/api/graph")
def graph(
    max_edges: int = 5000,
    _: Principal = Depends(get_principal),
) -> dict[str, Any]:
    """The crosswalk as a **table-level** graph, plus the bridges.

    The Crosswalk lists columns and the evidence map draws columns; neither
    answers the question a steward actually asks of a multi-source run —
    *"is there a table that links two silos?"* This endpoint answers it.

    A node is a **table** (``silo[.schema].asset``), an edge is an
    **identifier concept** that contains a column from each of two tables, and
    a **bridge** is a table that reaches two or more *other* silos. Bridging
    is the transitory-node case: a table holding a key from one silo and a key
    from another is precisely how two systems that share no column at all turn
    out to be joinable.

    The graph is built from the promoted pairs of the **served run** — the same
    ``weave.json`` the Crosswalk reads — through the same
    :func:`~mesh_silos.fabric.route_model.build_route_model` the SQL/dbt/Cypher
    exporters use, so a screen and an artefact cannot disagree about what the
    crosswalk says. ``held_back`` carries the ``CANDIDATE_LIKELY`` edges that
    would merge two strong concepts: reported, never joined, for a human to
    rule on.

    ``max_edges`` bounds the edge list (default 5000). The nodes and the
    **bridge list are always complete** — a bridge that fell off a page would
    be a wrong answer, not a truncated one — and when the edges are cut the
    payload says so in ``edges_truncated``.
    """
    max_edges = max(0, int(max_edges))
    path = _state.project.candidates_json_path
    empty = {
        "nodes": [],
        "edges": [],
        "bridges": [],
        "edges_truncated": False,
        "summary": {
            "tables": 0,
            "silos": 0,
            "edges": 0,
            "bridges": 0,
            "concepts": 0,
            "held_back": 0,
        },
    }
    if not path or not path.exists():
        return empty

    payload = json.loads(path.read_text(encoding="utf-8"))
    pairs: list[CandidatePair] = []
    for promo_pairs in payload.get("by_promotion", {}).values():
        for raw in promo_pairs:
            pairs.append(CandidatePair.from_dict(raw))

    row_counts: dict[str, int] = {}
    for silo in _state.project.silos:
        for asset in silo.get("assets", []):
            tid = ".".join(
                p for p in (silo.get("name", ""), asset.get("schema", ""), asset.get("name", "")) if p
            )
            row_counts[tid] = int(asset.get("row_count", -1))

    built = build_relationship_graph(
        pairs,
        row_counts=row_counts,
        silo_engines=_silo_engines(),
        silo_unreadable=_silo_unreadable(),
    )
    return built.to_dict(max_edges=max_edges)


def _route_health_report() -> dict[str, Any]:
    """Probe every data route the interface reads, and say which are serving.

    The interface used to derive a single ``unverified`` flag from **one** probe
    to ``/api/overview``, so if ``/overview`` answered and ``/artifacts`` was
    down, the page reported the whole app as verified while one of its panels
    was serving nothing. This endpoint answers per **route**, so each panel can
    be marked from its own health.

    A probe is a real precondition, not a declaration: the crosswalk routes are
    marked down when their file is missing or unparseable, ``/api/artifacts``
    when its output directory is gone, ``/api/compliance`` when the signed chain
    fails to verify. ``/api/overview`` and ``/api/silos`` depend only on
    in-memory state, so they are asserted reachable rather than faked.

    Shape (the contract the front's C6 consumes)::

        {"ok": bool, "checked": int, "unhealthy": int,
         "routes": [{"path": str, "ok": bool, "detail": str}, ...]}

    ``ok`` is the AND over the routes, so it is true only when every route a
    page reads is healthy — which is the property the single-probe flag could
    not express.
    """
    p = _state.project
    routes: list[dict[str, Any]] = []

    def record(path: str, detail: str, healthy: bool = True) -> None:
        routes.append({"path": path, "ok": healthy, "detail": detail})

    record("/api/overview", f"{len(p.silos)} silo(s) in state")
    record("/api/silos", f"{len(p.silos)} silo(s) in state")

    # /api/pairs and /api/graph read the same on-disk crosswalk, so they share
    # one precondition and one failure mode -- reported on both rows, because a
    # page reads only one of them.
    cand = p.candidates_json_path
    if cand is None:
        for path in ("/api/pairs", "/api/graph"):
            record(path, "no weave yet — the route answers empty, not an error", healthy=False)
    elif not Path(cand).exists():
        for path in ("/api/pairs", "/api/graph"):
            record(path, f"{Path(cand).name} is missing", healthy=False)
    else:
        try:
            payload = json.loads(Path(cand).read_text(encoding="utf-8"))
            n = sum(len(v) for v in (payload.get("by_promotion") or {}).values())
            for path in ("/api/pairs", "/api/graph"):
                record(path, f"{n} pair(s) in {Path(cand).name}")
        except (OSError, ValueError) as exc:
            for path in ("/api/pairs", "/api/graph"):
                record(path, f"unreadable crosswalk ({type(exc).__name__})", healthy=False)

    if p.weave_json_path is None:
        record("/api/artifacts", "no weave output directory yet", healthy=False)
    else:
        out_dir = Path(p.weave_json_path).parent
        if out_dir.is_dir():
            # ``_artifact_payload``, not a separate count: the probe has to
            # report on what the route serves, and it did not always. The
            # number is the same one the route's ``items`` carries, so the
            # envelope cannot change what this line says.
            n = len(_artifact_payload(out_dir)["items"])
            record("/api/artifacts", f"{n} file(s) in {out_dir.name}")
        else:
            record("/api/artifacts", f"{out_dir} is missing", healthy=False)

    log = _api_audit_log_path()
    record("/api/audit", f"signed log {log.name} " + ("present" if log.exists() else "not written yet"))

    verified, entries, anchored = _verify_api_signed_log()
    if entries == 0 and not verified:
        # No decisions recorded yet is not a failure: there is nothing to verify.
        record("/api/compliance", "no API decisions recorded yet")
    else:
        record(
            "/api/compliance",
            f"{entries} entry(s), verified={verified}, anchored={anchored}",
            healthy=verified,
        )

    unhealthy = [r for r in routes if not r["ok"]]
    return {
        "ok": not unhealthy,
        "checked": len(routes),
        "unhealthy": len(unhealthy),
        "routes": routes,
    }


@app.get("/api/health/routes")
def route_health(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Per-route health for the interface's data panels (see the block above).

    Each entry names the API route the panel reads and whether it is serving,
    with a one-line ``detail`` a person can act on. It replaces the single-probe
    ``unverified`` flag, which read one route and marked them all.
    """
    return _route_health_report()


@app.get("/api/audit")
def audit(
    offset: int = 0,
    limit: int = 100,
    kind: str | None = None,
    order: str = "oldest",
    _: Principal = Depends(get_principal),
) -> dict[str, Any]:
    """Return a page of audit entries.

    Filters: ``kind`` (substring match), ``offset`` / ``limit``, ``order``.

    ``items`` is a bounded in-memory read cache, so the response also
    carries what a compliance reader needs to interpret it: the path of
    the signed chain that is the actual record, whether that chain is
    anchored, the mirror's cap, and how many entries the cap has
    evicted. Nothing here is dropped without a count being published.

    ``order`` is ``oldest`` (default, chronological) or ``newest``. The
    mirror evicts from the **front**, so it retains the most recent
    ``mirror_cap`` entries — which means paging from offset 0 with the
    default order hands back the oldest surviving events. The audit screen
    did exactly that with ``limit=100`` and then labelled the result "N
    entries", so an operator who had just signed a decision through the
    review queue could not find it: the entry was on the last page of a log
    the screen never paged past. ``newest`` exists so the interface can show
    the tail of the chain, which is the end a person actually looks at.

    Full chain verification is deliberately *not* done per page — it reads
    the whole file and this endpoint pages. ``GET /api/compliance`` is
    where the custody claim is published, and it verifies.
    """
    limit = max(1, min(int(limit), 1000))
    offset = max(0, int(offset))
    if order not in ("oldest", "newest"):
        raise MeshSilosError(
            E011_INVALID_PARAMETER,
            f"order must be 'oldest' or 'newest', got {order!r}",
            http_status=400,
        )
    entries = list(_state.project.audit_entries)
    if kind:
        entries = [e for e in entries if kind in str(e.get("kind", ""))]
    if order == "newest":
        entries.reverse()
    total = len(entries)
    page = entries[offset : offset + limit]
    return {
        "items": page,
        "total": total,
        "offset": offset,
        "limit": limit,
        "order": order,
        # The mirror is not the chain: it also holds operational events that
        # were never signed. Say so, and let each entry's own `durable` flag
        # mark which set it belongs to.
        "scope": "in-memory read mirror; durable=true entries are also in the signed chain",
        **audit_trail_status(),
    }


@app.get("/api/jobs")
def jobs(_: Principal = Depends(get_principal)) -> list[dict[str, Any]]:
    return [j.__dict__ for j in _state.project.jobs]


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str, _: Principal = Depends(get_principal)) -> dict[str, Any]:
    for j in _state.project.jobs:
        if j.id == job_id:
            return j.__dict__
    raise MeshSilosError("MESH_E007", tp("errors.job_not_found", job_id=job_id), http_status=404)


@app.post("/api/jobs/weave", status_code=202)
def start_weave(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    require_role(_, "POST /jobs/weave")
    _state.project.require_silos()
    job = _queue.submit_weave()
    return job.__dict__


@app.get("/api/compliance")
def compliance(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    return _compliance_payload(_state.project)


@app.get("/api/artifacts")
def artifacts(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    """What the run produced, **and what it did not**.

    The list alone cannot answer the question the interface actually asks. A
    project with no enum-shaped columns writes no translation tables, and a
    client looking at an empty ``translation_tables/`` cannot tell "the product
    had nothing to write" from "nobody looked" — two states that need different
    words on screen. So this route reports the difference against the one
    definition of the set (:data:`mesh_silos.outputs.artefact_set.PRODUCED_BY_EVERY_PATH`)
    instead of leaving the client to infer it from an absence:

        {"items": [...], "produced_groups": [...], "missing_groups": [...]}

    ``items`` keeps its flat shape and its values, so every entry that was here
    before is still here, byte for byte. The two group lists are the envelope:
    **this is a breaking change to the response shape**, and it is deliberate —
    a client that reads the body as an array fails loudly on the first request
    rather than quietly rendering "nothing produced" over a screenshot that
    should have said "not produced by this run".

    ``missing_groups`` never carries a flat file name. ``weave.json`` is not a
    group, and mixing the two would make the field mean "everything absent",
    which is not a thing a screen can act on.
    """
    p = _state.project
    if not p.weave_json_path:
        return _artifact_payload(None)
    return _artifact_payload(Path(p.weave_json_path).parent)


def _artifact_payload(out_dir: Path | None) -> dict[str, Any]:
    """The ``/api/artifacts`` body for ``out_dir``, or for no run at all.

    ``produced_groups`` is read off the entries that were actually collected,
    not off ``Path.is_dir()``. The difference is not academic:
    ``write_translation_tables`` calls ``mkdir(parents=True, exist_ok=True)``
    **before** it knows whether it has anything to write, so a run that samples
    no enum values leaves an **empty** ``translation_tables/`` on disk `[M]`. A
    directory test would then report the group as produced on exactly the
    project where it has nothing to offer, which is the failure this field
    exists to prevent. A group is produced when it holds at least one artefact,
    and an empty shelf is not a delivery.

    ``groups`` is the tuple from :func:`_artifact_group_names`, so both lists
    come out in the order the definition module states them; the union of the
    two is that tuple by construction, which is what keeps a group added to
    ``PRODUCED_BY_EVERY_PATH`` from being silently absent here.
    """
    items = (
        _artifact_entries(out_dir)
        if out_dir is not None and out_dir.is_dir()
        else []
    )
    groups = _artifact_group_names()
    # ``GROUP_EXPLANATION_NAME`` is a file *about* the group, not an artefact of
    # it: `write_translation_tables` leaves a README.txt in a directory it has
    # nothing to put in, so that an empty folder is not mute. Counting it would
    # report the group as produced on exactly the runs that produced nothing —
    # the field would be decoration in the case it exists for. One constant,
    # imported from the module that defines the set, so the writer and this
    # route cannot disagree about which file is the explanation.
    from ..outputs.artefact_set import GROUP_EXPLANATION_NAME

    present = {
        item["group"]
        for item in items
        if "group" in item and PurePosixPath(item["name"]).name != GROUP_EXPLANATION_NAME
    }
    return {
        "items": items,
        "produced_groups": [g for g in groups if g in present],
        "missing_groups": [g for g in groups if g not in present],
    }


def _artifact_entries(out_dir: Path) -> list[dict[str, Any]]:
    """Every artefact under ``out_dir``: flat files **and** produced directories.

    One walk, reached by both ``GET /api/artifacts`` (through
    :func:`_artifact_payload`) and the ``/api/health/routes`` probe. Those two
    had the same blind spot written out twice — ``iterdir`` keeping only
    ``f.is_file()`` — so both the endpoint and the report about the endpoint
    skipped ``translation_tables/`` and ``compliance/``. A report that counts
    something different from what it reports on is the same defect as an
    endpoint that cannot serve what the product writes.

    Not everything the product writes is a file at the top of ``out/``.
    ``translation_tables/`` and ``compliance/`` are **directories**, and skipping
    them is how this product came to write translation tables that its own API
    could neither show nor serve. Each file inside is named by its path relative
    to ``out/`` — the exact string the download endpoint accepts — and carries a
    ``group``. The flat array keeps its shape, the entries that were already here
    keep their values, and a client that reads ``name``/``size`` is unaffected.
    """
    items: list[dict[str, Any]] = []
    for f in sorted(out_dir.iterdir()):
        if f.is_file():
            items.append({"name": f.name, "size": f.stat().st_size})
    for group in _artifact_group_names():
        group_dir = out_dir / group
        if not group_dir.is_dir():
            continue
        # One level, files only — the same bound ``_safe_artifact_path``
        # enforces. Walking deeper here would list names the download endpoint
        # refuses, which is the defect this whole change is about.
        for f in sorted(group_dir.iterdir()):
            if f.is_file():
                items.append({
                    "name": f"{group}/{f.name}",
                    "size": f.stat().st_size,
                    "group": group,
                })
    # Sorted as a whole, which is what this endpoint already promised. The
    # pre-existing entries keep their relative order; they are simply
    # interleaved with the ones the directories contribute.
    items.sort(key=lambda item: item["name"])
    return items


def _artifact_group_names() -> tuple[str, ...]:
    """The directory artefacts, read from the one definition of the set.

    Imported inside the function on purpose: ``app.py`` is imported by the
    launcher and by every test, and a module-level import here would load the
    outputs package before anything is doing anything.

    Read from :data:`mesh_silos.outputs.artefact_set.PRODUCED_BY_EVERY_PATH`
    and not written out again. That module exists precisely so that "which
    artefacts exist" has one answer — it was written after ``verify`` and
    ``export`` drifted apart for three releases — and a second literal list
    here would be that same defect in a new place. A directory artefact added
    there appears in this listing without anyone remembering to add it.
    """
    from ..outputs.artefact_set import PRODUCED_BY_EVERY_PATH

    return tuple(entry[:-1] for entry in PRODUCED_BY_EVERY_PATH if entry.endswith("/"))


#: Directory levels a download name may carry under ``out/``. One level, so
#: ``translation_tables/dni.csv`` is servable and ``a/b/c.csv`` is not. The
#: produced set nests exactly one level (``translation_tables/*.csv``,
#: ``compliance/*.md``), so the bound matches the layout and a reader can
#: check one against the other. It is also what keeps the wider route pattern
#: below — which has to be wider, see there — from being a wider hole.
_ARTIFACT_MAX_DEPTH = 1


def _safe_artifact_path(name: str) -> Path:
    """Resolve an artefact name to an on-disk path under the project's
    ``out/`` directory. Blocks an empty name, a ``..`` component, an absolute
    path, a Windows drive letter or URI scheme, and a backslash; allows at
    most :data:`_ARTIFACT_MAX_DEPTH` directory levels. Used by the
    per-artefact download endpoint below.

    ``PurePosixPath`` and not ``Path``: the name arrives from a URL path,
    which is POSIX-separated on every platform, and on Windows ``Path('x')``
    also accepts ``x\\y`` — two spellings of one hazard with only one of them
    checked. The ``relative_to`` check at the end is what actually guarantees
    the file is under ``out/``; every test above it exists so that the
    *message* names the hazard instead of saying "invalid path".
    """
    if not name or "\\" in name:
        raise MeshSilosError("MESH_E001", tp("errors.invalid_artefact_name", name=name), http_status=400)
    parts = PurePosixPath(name).parts
    if (
        not parts
        or ".." in parts
        or any(part in ("", "/") for part in parts)
        or ":" in parts[0]
        or len(parts) - 1 > _ARTIFACT_MAX_DEPTH
    ):
        raise MeshSilosError("MESH_E001", tp("errors.invalid_artefact_name", name=name), http_status=400)
    base = _state.project.weave_json_path
    if not base:
        raise MeshSilosError("MESH_E001", t("errors.no_artefacts_yet"), http_status=404)
    out_dir = base.parent.resolve()
    target = (out_dir / PurePosixPath(name)).resolve()
    try:
        target.relative_to(out_dir)
    except ValueError:
        raise MeshSilosError("MESH_E001", tp("errors.path_traversal_blocked", name=name), http_status=400)
    if not target.is_file():
        raise MeshSilosError("MESH_E007", f"Artefact not found: {name}", http_status=404)
    return target


@app.get("/api/artifacts/{name:path}")
def download_artifact(name: str, _: Principal = Depends(get_principal)) -> FileResponse:
    # ``{name:path}`` and not ``{name}``. A single path segment cannot match
    # ``translation_tables/dni.csv`` at all, so the request never reached this
    # handler and the guard below was never what decided — it 404'd at the
    # router, one layer earlier, where no error message of ours could explain
    # why. The depth bound in ``_safe_artifact_path`` is what keeps the wider
    # pattern from being a wider hole.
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
    # ``filename=target.name``, not ``name``: a nested name would otherwise be
    # put into ``Content-Disposition`` with a slash in it, and a client that
    # honours the header would save it as a path rather than as a file.
    return FileResponse(target, filename=target.name, media_type=media)


@app.get("/api/compliance/{doc_name}")
def download_compliance_doc(doc_name: str, _: Principal = Depends(get_principal)) -> FileResponse:
    # The guard and the path must agree on the *same* string. The guard
    # tested ``doc_name.upper()`` while the path used the raw ``doc_name``,
    # so ``dpia.md`` passed the guard and was then opened verbatim: it
    # resolved on a case-insensitive filesystem (Windows) and 404'd on
    # Linux for the same input. The guard still canonicalises for the
    # comparison, and the *canonical on-disk name* is what is opened.
    canonical = {"DPIA.MD": "DPIA.md", "DPA.MD": "DPA.md"}.get(doc_name.upper())
    if canonical is None:
        raise MeshSilosError("MESH_E001", f"Unknown compliance doc: {doc_name!r}", http_status=400)
    target = (_out_dir() / "compliance" / canonical).resolve()
    if not target.is_file():
        raise MeshSilosError("MESH_E007", f"{canonical} not generated yet", http_status=404)
    return FileResponse(target, filename=canonical, media_type="text/markdown")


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


@app.post("/api/review", status_code=201)
def submit_review(req: ReviewRequest, principal: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Persist a reviewer decision in the signed audit chain.

    Writes to the audit log with the reviewer's identity (so the chain
    of custody records who, not just that something happened), and the
    chain is the same Ed25519-signed, hash-chained log the CLI writes and
    the DPIA claims — the entry survives a restart because it is on disk,
    not because the process stayed up. ``audit`` in the response is the
    custody receipt: chain hash, path, and whether the chain is anchored
    against a pinned key. If the chain cannot be written the request
    answers 503 and nothing is recorded: a 201 for a decision in no one's
    custody is the defect this replaced.

    Role-gate: steward + reviewer only (``engineer`` excluded — see
    ``mesh_silos.backend.auth.ROLE_MATRIX["POST /review"]``). An engineer builds
    the candidate pairs, so letting engineers accept or reject them
    would defeat the separation of duties this audit trail exists to
    evidence.

    Revocation is enforced upstream by ``get_principal``:
    ``verify_token`` re-reads the user row on every request, so a
    revoked token or a disabled account answers 401 and this handler
    never runs — measured, not assumed, and pinned by
    ``tests/integration/test_api_decision_custody.py``.
    """
    require_role(principal, "POST /review")
    receipt = record_audit(
        "review.decision",
        {
            "pair_key": req.pair_key,
            "decision": req.decision,
            "rationale": req.rationale,
            "reviewer": principal.sub,
        },
    )
    return {
        "ok": True,
        "reviewer": principal.sub,
        "decision": req.decision,
        "audit": receipt,
    }


class DirectionOverrideRequest(BaseModel):
    pair_key: str = Field(..., min_length=1, max_length=512)
    # The four measured directions only. ``?`` (unmeasurable) is deliberately
    # not settable here: a reviewer asserts a known cardinality, they do not
    # assert "I do not know". Clearing an override is a separate gesture.
    direction: str = Field(..., pattern=r"^(1:1|1:X|X:1|X:X)$")
    rationale: str = Field("", max_length=2000)

    @field_validator("pair_key")
    @classmethod
    def _safe_pair_key(cls, v: str) -> str:
        if any(ord(c) < 32 for c in v):
            raise ValueError("pair_key contains control characters")
        if "<->" not in v:
            raise ValueError("pair_key must contain '<->'")
        return v


@app.post("/api/pairs/direction", status_code=201)
def set_pair_direction(
    req: DirectionOverrideRequest, principal: Principal = Depends(get_principal)
) -> dict[str, Any]:
    """Record a hand-set cardinality for a promoted pair.

    The inferred direction (``mesh_silos/core.py::cardinality_from_uniqueness``)
    is only as good as the profiler's sample, and a data steward often knows
    better — the header table and its lines, a lookup and its users. This
    endpoint is how that knowledge is asserted, and it is recorded exactly
    like a review decision: in the Ed25519-signed, hash-chained log with the
    reviewer's identity, so the override has *custody* and not merely
    authority. It is then persisted beside the weave, in
    ``pair_directions.json``, because ``weave.json`` is rewritten on every run
    and would otherwise erase it.

    Role-gate: steward + reviewer only. An engineer builds the candidate
    pairs, so letting an engineer also declare the cardinality would defeat
    the separation of duties this trail exists to evidence — the same reason
    engineers are kept out of ``POST /review``.
    """
    require_role(principal, "POST /pairs/direction")
    receipt = record_audit(
        "pair.direction",
        {
            "pair_key": req.pair_key,
            "direction": req.direction,
            "rationale": req.rationale,
            "reviewer": principal.sub,
        },
    )
    overrides = _load_direction_overrides()
    overrides[req.pair_key] = {
        "direction": req.direction,
        "rationale": req.rationale,
        "reviewer": principal.sub,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    try:
        _save_direction_overrides(overrides)
    except OSError as exc:
        # The decision is already in custody above; say plainly that it was
        # recorded but not applied, so nobody believes the screen.
        raise MeshSilosError(
            "MESH_E010",
            f"The decision was recorded in the signed audit log but the override "
            f"could not be applied ({type(exc).__name__}: {exc}). Re-apply it.",
            http_status=500,
        ) from exc
    return {
        "ok": True,
        "reviewer": principal.sub,
        "direction": req.direction,
        "audit": receipt,
    }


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


_INTAKE_DIR = Path(
    os.environ.get("MESH_INTAKE_DIR") or (_data_roots()[0] / "intake")
).resolve()


def _reject_if_oversize(request: Request) -> None:
    """FastAPI dependency that rejects bodies the size-limit middleware
    marked as oversized with a 413 before Pydantic gets to them.
    """
    state = request.scope.get("state") or {}
    flag = state.get("mesh_silos_oversize", False)
    if flag:
        cap = int(os.environ.get("MESH_REQUEST_MAX_BYTES", "5242880"))
        raise HTTPException(status_code=413, detail=f"body exceeds {cap} bytes")


def _refuse_symlink_target(target: Path, boundary: Path) -> None:
    """Refuse a destination that leaves ``boundary``, however it does.

    :meth:`Path.resolve` follows *every* component, so this one call
    covers both escapes the audit found: a symlinked final component
    (``$INTAKE_DIR/framework.yml`` pointing out of the tree) and a
    symlinked *parent directory* inside the tree. Both resolve to a path
    outside ``boundary`` and are refused here.

    ``boundary`` is the resolved ``$MESH_INTAKE_DIR`` rather than
    ``$MESH_DATA_ROOT``: by default the intake directory *is*
    ``<data root>/intake``, so this is the same directory, and when an
    operator points ``$MESH_INTAKE_DIR`` somewhere else it is the
    smaller and stricter of the two. That matters because a symlink aimed
    at the silo data the orchestrator holds is *inside* the data root
    while being outside the intake directory — a data-root-only check
    would wave that through, and this endpoint promises the draft never
    reaches it.

    The check and the write are then made unable to disagree by
    :func:`_write_no_follow`, which never opens the destination name for
    writing at all.
    """
    resolved = target.resolve()
    if not _is_within(resolved, [boundary]):
        raise MeshSilosError(
            "MESH_E001",
            f"Refusing to write outside {boundary}: {target} resolves to {resolved}",
            http_status=400,
        )
    if os.path.islink(target):
        raise MeshSilosError(
            "MESH_E001",
            f"Refusing to follow a symlink at the destination: {target}",
            http_status=400,
        )


def _write_no_follow(target: Path, payload: str) -> None:
    """Write ``payload`` to ``target`` without ever opening the name.

    The audit's finding was that ``Path.write_text`` both resolved the
    path and then followed a symlink at the final component, so the file
    the check saw and the file the bytes landed in could be two different
    files. Rather than close that gap with a flag, the destination name is
    never opened for writing at all:

    1. The bytes go to a sibling temporary file created with
       ``O_CREAT | O_EXCL`` — one syscall that fails if the name already
       exists, so the descriptor provably refers to a brand-new regular
       file this process created, in the directory the check approved. It
       cannot be a symlink and it cannot be a file somebody else owns.
    2. ``os.replace`` moves that file onto the destination name. On POSIX
       this is ``rename(2)`` and on Windows it is ``MoveFileExW``; both
       rewrite the *directory entry* and neither dereferences a symlink
       at the final component. Measured on this machine: replacing a name
       that was a symlink left the symlink's destination byte-for-byte
       unchanged and turned the name into a regular file.

    ``O_NOFOLLOW`` is deliberately not used and could not carry the fix
    alone: it does not exist on Windows (measured —
    ``hasattr(os, "O_NOFOLLOW")`` is ``False``), so a check-and-open built
    on it would protect POSIX and nothing else. This pair is atomic on
    both platforms.

    The residual race is the parent *directory* being swapped between the
    resolution in :func:`_refuse_symlink_target` and the open below. It
    needs write access to the intake directory itself, which is operator
    configuration rather than anything this endpoint hands to a caller.

    Consequence worth stating rather than discovering: the destination is
    *replaced*, not truncated in place, so on POSIX the draft ends up with
    the temporary file's ``0600`` (previously whatever mode the file had,
    usually ``0644``) and on Windows it re-inherits the intake directory's
    ACL. Nothing but this endpoint writes that file.
    """
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".framework-", suffix=".tmp")
    try:
        # ``newline=""`` (v0.8.68): text mode translates ``\n`` to ``\r\n`` on
        # Windows, and the caller hashes the payload *before* it lands here.
        # Measured: a five-line draft was stored with five extra bytes, so the
        # ``sha256`` and ``bytes`` the endpoint returned described a file that
        # was not on disk, and an auditor recomputing the digest from the file
        # got a different answer from the one in the record. The receipt has to
        # be over the bytes that were written, so nothing may rewrite them
        # between the hash and the write.
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(payload)
        _replace_with_retry(tmp_name, target)
    except OSError:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _replace_with_retry(tmp_name: str, target: Path, *, attempts: int = 10,
                        delay: float = 0.05) -> None:
    """``os.replace`` the draft into place, tolerating a transient Windows lock.

    On Windows ``os.replace`` is ``MoveFileExW``, which fails with
    ``PermissionError [WinError 5]`` when *anything* holds the destination
    open — a virus scanner, a sync client, an indexer. That is not an error
    the operator caused and not one they can act on; it is contention, and
    it clears in milliseconds. This endpoint is the one path that rewrites a
    file in place, and it was the source of the intermittent
    ``test_intake_save_is_rate_limited`` failure: on a OneDrive-backed
    checkout the rename raced the sync client and the whole request 500'd.

    Retry briefly, then give up and raise the original error, so a genuine
    permission problem (a truly read-only directory) still surfaces.
    """
    last: PermissionError | None = None
    for _ in range(max(1, attempts)):
        try:
            os.replace(tmp_name, target)
            return
        except PermissionError as exc:  # WinError 5: destination in use
            last = exc
            time.sleep(delay)
    if last is not None:
        raise last


@app.post("/api/intake/save", status_code=200)
def save_intake(
    req: IntakeSaveRequest,
    principal: Principal = Depends(get_principal),
    request: Request = None,
    _: None = Depends(_reject_if_oversize),
) -> dict[str, Any]:
    """Persist the analyst's framework draft.

    Lives under ``$MESH_INTAKE_DIR`` (default ``<data root>/intake``),
    never reaches the silo data the orchestrator already holds.
    The audit log captures the file size + content sha256 so the
    draft is reproducible.

    The destination is refused when it resolves outside that directory,
    including through a symlink at the file *or* at a parent directory
    inside it, and the write itself never opens the destination name —
    see :func:`_refuse_symlink_target` and :func:`_write_no_follow`.
    """
    require_role(principal, "POST /intake/save")
    _INTAKE_DIR.mkdir(parents=True, exist_ok=True)
    target = _INTAKE_DIR / "framework.yml"
    _refuse_symlink_target(target, _INTAKE_DIR.resolve())
    _write_no_follow(target, req.framework_yaml)

    # One encoding, hashed once, and the same number in the response and in the
    # audit entry (v0.8.68). ``len(req.framework_yaml)`` is a *character* count:
    # for a draft with an "ñ" or a "€" it disagreed with the length of the bytes
    # that were hashed and written, so the two halves of the receipt described
    # different files. The digest was always over the encoded form; the length
    # now is too.
    raw = req.framework_yaml.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    _state.project.append_audit(
        "intake.save",
        {
            "path": str(target),
            "bytes": len(raw),
            "sha256": digest,
            "author": principal.sub,
        },
    )
    return {"ok": True, "path": str(target), "sha256": digest, "bytes": len(raw)}


class IntakeDocumentRequest(BaseModel):
    """A local document the analyst wants mined for framework evidence."""

    filename: str = Field(..., min_length=1, max_length=255)
    content_base64: str = Field(..., min_length=1)

    @field_validator("filename")
    @classmethod
    def _safe_filename(cls, v: str) -> str:
        """The client filename is a *label*, never a path.

        ``../../etc/passwd`` and ``C:\\windows\\x.pdf`` are both legal
        upload names in the wild and neither may influence where anything
        lands on disk, so the stored name is derived from the bytes, not
        from this string (see ``_document_id``). We still reject control
        characters and path separators here so the audit log cannot be
        fed newlines.
        """
        if any(ch in v for ch in ("/", "\\", "\x00")) or any(ord(ch) < 32 for ch in v):
            raise ValueError("filename must not contain path separators or control characters")
        return v

    @field_validator("content_base64")
    @classmethod
    def _bounded(cls, v: str) -> str:
        cap = int(os.environ.get("MESH_INTAKE_MAX_DOC_BYTES", str(8 * 1024 * 1024)))
        if len(v) > (cap * 4) // 3 + 8:
            raise ValueError(f"content_base64 exceeds {cap} bytes of decoded document")
        return v


def _document_id(filename: str, raw: bytes) -> str:
    """Storage name for an intake document: content-addressed, never client-controlled."""
    # Local import: mesh_silos.fabric.__init__ pulls the whole exporter
    # registry, and the backend has no business loading it to name a file.
    from mesh_silos.fabric.identifiers import slugify

    digest = hashlib.sha256(raw).hexdigest()[:16]
    suffix = Path(filename).suffix.lower()
    stem = slugify(Path(filename).stem, max_length=40, fallback="document")
    return f"{stem}-{digest}{suffix}"


@app.post("/api/intake/document", status_code=200)
def intake_document(
    req: IntakeDocumentRequest,
    principal: Principal = Depends(get_principal),
    request: Request = None,
    _: None = Depends(_reject_if_oversize),
) -> dict[str, Any]:
    """Extract text from an uploaded document and persist only the redacted form.

    The browser has no filesystem access in an air-gapped deployment, so
    the document travels as base64 in the body (bounded by the global
    request cap) and is written to a scratch file purely so
    :func:`mesh_silos.extractors.extract` can dispatch on a real suffix.

    Three properties this endpoint is built to hold:

    1. **No raw PII is ever persisted.** The scratch file is deleted in a
       ``finally`` regardless of outcome, and the only artefact that
       survives is the redacted text. An operator reading the intake
       directory sees pseudonyms, never the mailbox the document held.
    2. **The client filename cannot choose a path.** Storage names are
       ``slugify(stem)-<sha256 prefix><suffix>``, so traversal is not
       reachable even if the validator above were removed.
    3. **Degradation is reported, not faked.** A scanned PDF with no text
       layer returns ``warnings`` naming the OCR route instead of an
       empty success, and a format whose backend is missing returns 501
       with the install hint rather than pretending to have read it.
    """
    require_role(principal, "POST /intake/document")
    import base64

    from mesh_silos.extractors import (
        SUPPORTED_SUFFIXES,
        ExtractionError,
        ExtractionUnavailable,
        extract,
    )

    suffix = Path(req.filename).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise HTTPException(
            status_code=415,
            detail=(
                f"unsupported document type '{suffix or '(none)'}'. "
                f"supported: {', '.join(SUPPORTED_SUFFIXES)}"
            ),
        )
    try:
        raw = base64.b64decode(req.content_base64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="content_base64 is not valid base64") from None

    _INTAKE_DIR.mkdir(parents=True, exist_ok=True)
    scratch_dir = _INTAKE_DIR / "_scratch"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    doc_id = _document_id(req.filename, raw)
    # The scratch name keeps the real suffix on purpose: ``extract``
    # dispatches on it, and a ``.part`` marker would make every document
    # look unsupported.
    scratch = scratch_dir / doc_id
    raw_sha = hashlib.sha256(raw).hexdigest()

    try:
        scratch.write_bytes(raw)
        # The extractor re-reads only this scratch path; it never opens
        # anything the client named.
        result = extract(scratch)
    except ExtractionUnavailable as exc:
        raise HTTPException(status_code=501, detail=f"extractor unavailable: {exc}") from None
    except ExtractionError as exc:
        raise HTTPException(status_code=422, detail=f"could not extract document: {exc}") from None
    finally:
        scratch.unlink(missing_ok=True)

    out_dir = _INTAKE_DIR / "documents"
    out_dir.mkdir(parents=True, exist_ok=True)
    stored = out_dir / f"{doc_id}.txt"
    stored.write_text(result.text, encoding="utf-8")
    digest = hashlib.sha256(result.text.encode("utf-8")).hexdigest()

    _state.project.append_audit(
        "intake.document",
        {
            "document_id": doc_id,
            "filename": req.filename,
            "kind": result.kind,
            "pages": result.pages,
            "source_bytes": len(raw),
            "source_sha256": raw_sha,
            "redacted_bytes": len(result.text.encode("utf-8")),
            "redacted_sha256": digest,
            "redacted_kinds": list(result.redacted_kinds),
            "warnings": list(result.warnings),
            "path": str(stored),
            "author": principal.sub,
        },
    )
    return {
        "ok": True,
        "document_id": doc_id,
        "path": str(stored),
        "sha256": digest,
        "text": result.text,
        "kind": result.kind,
        "pages": result.pages,
        "warnings": list(result.warnings),
        "redacted_kinds": list(result.redacted_kinds),
        "source_bytes": len(raw),
        "redacted_bytes": len(result.text.encode("utf-8")),
    }


@app.get("/api/intake/capabilities")
def intake_capabilities(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    """What this installation can actually read right now.

    Same purpose as ``mesh_silos.connectors.unavailable_schemes()``: the UI
    hides the upload control for a format this machine cannot decode,
    instead of accepting a file and failing after the analyst has
    already typed around it.
    """
    from mesh_silos.extractors import SUPPORTED_FORMATS, available_formats, unavailable_formats

    return {
        "formats": list(SUPPORTED_FORMATS),
        "available": available_formats(),
        "unavailable": unavailable_formats(),
    }


@app.get("/air-gap")
def air_gap(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    """Evidence endpoint for the air-gap control (ENS media).

    v0.6.3 finding F3: this used to return ``{"ok": true}`` from a probe
    that installed its own raising stub, so it could not fail — an
    auditor reading it was reading a control that reported success by
    construction. It now exercises the *live* callables and reports, per
    vector, whether the guard intercepted the attempt, plus the escape
    hatch if one is open. ``ok`` is still the summary bit an auditor
    wants, but it is now derived from the three vectors.
    """
    rep = air_gap_guard.probe()
    return {**rep.to_dict(), "status": air_gap_guard.status()}


# ---------------------------------------------------------------------------
# F7 — the API schema is not a public document.
# ---------------------------------------------------------------------------
# FastAPI auto-registers ``GET /openapi.json`` (17 KB of the whole route
# surface, every field name, every enums) plus the Swagger and ReDoc
# shells with no auth at all. Route surgery rather than constructor
# kwargs on purpose: ``mesh_silos/launcher.py`` already rewrites
# ``application.router.routes``, and dropping the routes here cannot be
# silently undone by a later edit to the FastAPI(...) call.
_UNAUTH_SCHEMA_ROUTES = frozenset({
    # FastAPI registers the auto-generated schema at the root; the
    # authenticated replacement lives under /api. v0.6.5 moved the
    # business API under /api, and this filter has to follow, or the
    # root copy leaks the full route surface with no token again.
    "/openapi.json",
    "/api/openapi.json",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
})
app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", "") not in _UNAUTH_SCHEMA_ROUTES]


@app.get("/api/openapi.json", include_in_schema=False)
def openapi_json(_: Principal = Depends(get_principal)) -> dict[str, Any]:
    """The OpenAPI document, behind the same auth as every other route.

    ``include_in_schema=False`` keeps it out of itself, and keeps
    ``ROLE_MATRIX`` parity intact: the matrix governs *API operations*,
    and the schema is a description of them rather than one.
    ``/docs`` and ``/redoc`` are gone rather than re-added behind auth:
    they are browser pages whose fetch of the schema carries no bearer
    token, so a "protected" docs page is a page that silently fails. An
    operator with a token can still curl this endpoint.
    """
    from fastapi.openapi.utils import get_openapi

    return get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
        tags=app.openapi_tags,
    )


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _compliance_payload(project) -> dict[str, Any]:
    """Compute a compliance readiness summary.

    0.1.1: numbers are now derived from the on-disk artefacts + the
    signed audit log instead of hard-coded. Heuristic (still under
    refinement in 0.2) but no longer lying.

    v0.8.38 (F8): ``audit_log_signed`` used to be
    ``has_signed = has_audit``, i.e. "a Python list is not empty" — the
    API published a signature claim about a log it never signed, and the
    decisions behind it were lost on restart. It is now measured from
    the chain the API actually appends to: ``verify()`` over that file,
    with the entry count and the anchor state beside it so a reader can
    tell "internally consistent" from "anchored custody".

    v0.8.38 (F9): that fix stopped short. ``has_signed`` was still
    ``signed_ok`` alone, and ``signed_ok`` is ``verify()`` *without* an
    anchor — measured, not reasoned: re-signing the whole API chain with
    a foreign key left ``audit_log_signed: true`` while
    ``audit_log_anchored`` sat right beside it saying ``false``. The UI
    renders that field as a green tick labelled "Audit log signed
    (Ed25519)", so a reader was shown a custody claim backed only by
    internal consistency — the precise defect v0.8.36 fixed in
    ``mesh_silos/compliance/readiness.py``, still live in the API path.

    So the field now means what its name says. ``audit_log_signed``
    requires the anchor, and the weaker property keeps its own honest
    name in ``audit_log_chain_intact``. Nothing is hidden by the change:
    both booleans are published side by side.
    """
    signed_ok, signed_entries, signed_anchored = _verify_api_signed_log()
    # "Signed" is a custody claim, so it is gated on the anchor. The
    # unanchored case is still reported, under a name that does not
    # over-read it.
    has_signed = signed_ok and signed_anchored
    # Resolved through one helper rather than four hard-coded ``./out``
    # strings: the score used to be computed against the *process working
    # directory*, so a DPIA written under ``$MESH_DATA_ROOT/out`` was not
    # credited and the number a reader was shown depended on where the
    # service had been launched from. ``sbom.json`` is an installation
    # artefact (``python tools/gen_sbom.py > sbom.json`` at the repo root),
    # not a data artefact, so it is anchored to the installation.
    out_dir = _out_dir()
    has_dpia = (out_dir / "compliance" / "DPIA.md").exists()
    has_dpa = (out_dir / "compliance" / "DPA.md").exists()
    has_annex = (out_dir / "compliance" / "annex_iv.md").exists()
    has_ens = (out_dir / "compliance" / "ens_readiness.md").exists()
    has_sbom = (_install_root() / "sbom.json").exists()
    has_chain = any(p.silos for p in [project])
    artefacts = sum([has_dpia, has_dpa, has_annex, has_ens, has_signed, has_sbom, has_chain])
    base = 0.5 + 0.07 * artefacts  # 50 % baseline + 7 % per artefact, cap 99 %
    # The seven inputs, published (BACK-B5, audit finding A8-1).
    #
    # ``artefacts`` above is a bare ``sum``, so four of the seven booleans were
    # computed, counted and then **thrown away**: the payload carried
    # ``sbom_present`` and ``chain_of_custody_present`` but never said whether the
    # DPIA, the DPA, Annex IV or the ENS report were on disk. Measured before this
    # change: deleting ``out/`` moved every score (rgpd 0.85 -> 0.57) while the
    # key set stayed identical, so a reader could not tell "your posture is 57 %"
    # from "I could not read your artefacts and scored you as if nothing were
    # there". That is the same defect ``_artifact_payload`` fixed for
    # ``/api/artifacts`` in BACK-B2 -- a number cannot say what is not there --
    # and it reached the one route a customer reads to decide whether to believe
    # the product.
    controls = {
        "dpia": has_dpia,
        "dpa": has_dpa,
        "annex_iv": has_annex,
        "ens_readiness": has_ens,
        "signed_chain": has_signed,
        "sbom": has_sbom,
        "chain_of_custody": has_chain,
    }
    return {
        "rgpd_score": min(base, 0.99),
        "lopdgdd_score": min(base * 0.97, 0.99),
        "eu_ai_act_score": min(base * 0.93, 0.99),
        "ens_media_score": min(base * 0.88, 0.99),
        "payroll_refused": True,
        "gdpr_art9_reduced": True,
        "audit_log_signed": has_signed,
        "audit_log_chain_intact": signed_ok,
        "audit_log_signed_entries": signed_entries,
        "audit_log_anchored": signed_anchored,
        "audit_trail": audit_trail_status(),
        "air_gap_enforced": air_gap_guard.air_gap_enforced(),
        "sbom_present": has_sbom,
        "chain_of_custody_present": has_chain,
        # What the score is made of, so the number is auditable: `present` of
        # `of` is exactly the count ``base`` was derived from, and a reader can
        # see which control is the one missing.
        "controls": controls,
        "controls_present": artefacts,
        "controls_total": 7,
        "out_dir_present": out_dir.is_dir(),
    }


# ---------------------------------------------------------------------------
# Error surface.
#
# Registered from a function, at the bottom of the module, on purpose:
# ``docs/`` and ``mesh_silos/compliance/generators.py`` cite this file as
# ``mesh_silos/backend/app.py:<line>``, so new code goes where it cannot move an
# anchor another document already depends on.
# ---------------------------------------------------------------------------


def _redact_detail(value: Any) -> Any:
    """Strip absolute paths out of an error payload, recursively.

    ``HTTPException.detail`` is a free-form value — a bare string, or the
    ``{"code", "message"}`` dict :func:`get_principal` raises — and
    several call sites interpolate an exception message into it. That is
    how an absolute scratch path under the operator's home directory
    reached a 422: the extractor messages embed ``{path}`` and this
    handler is the one channel those messages escape through. Keys are
    left alone; only values are redacted, so an error keeps its shape.
    """
    if isinstance(value, str):
        return _redact_paths(value)
    if isinstance(value, dict):
        return {k: _redact_detail(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_detail(v) for v in value]
    return value


def _route_requires_auth(request: Request) -> bool:
    """Whether the matched route is behind :func:`get_principal`.

    Read off the resolved route rather than assumed, because one route
    in this app is deliberately public: ``POST /api/auth/token`` must
    answer its own validation error to a caller who has no token yet,
    or logging in would be impossible. An unresolvable route counts as
    protected — the failure mode we are fixing here is *leaking*, and
    nothing proves an unknown route is public.
    """
    route = request.scope.get("route")
    dependant = getattr(route, "dependant", None)
    if dependant is None:
        return True
    return any(
        getattr(dep.call, "__name__", None) == "get_principal"
        for dep in dependant.dependencies
    )


def _auth_failure_response(exc: HTTPException) -> JSONResponse:
    """The auth gate's own answer, byte for byte.

    Reusing ``get_principal``'s ``detail`` is the point: a caller who
    fails authorisation must not be able to tell *why* the request was
    turned away — that difference is the oracle.
    """
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


def _register_error_handlers() -> None:
    """Authenticate before validating, and never echo the server's layout.

    Two defects, one handler each.

    1. **A 422 was an endpoint-discovery oracle.** FastAPI parses and
       decodes the body *before* it runs dependencies, so a malformed
       body answered ``422`` to an unauthenticated caller while a
       well-formed one answered ``401`` from :func:`get_principal`.
       The difference tells a stranger that the route exists and that it
       takes JSON. Every validation error is therefore re-checked
       against :func:`get_principal` first and, when that fails,
       answered with the auth failure itself — same status, same body.
       A dependency cannot do this: by the time a dependency runs, the
       body has already been decoded.
    2. **A validation error carried the request payload back.**
       Pydantic's default payload echoes the offending ``input`` — for
       ``POST /api/intake/document`` that is an entire base64 document,
       written into whatever logs the response — and ``ctx`` carries the
       raw validator message. Both are dropped. ``loc`` and the
       redacted ``msg`` stay, because a legitimate caller needs to know
       *which field* was wrong, not what the server holds.
    """
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        try:
            if _route_requires_auth(request):
                get_principal(request.headers.get("authorization"))
        except HTTPException as auth_exc:
            return _auth_failure_response(auth_exc)
        return JSONResponse(
            status_code=422,
            content={
                "detail": [
                    {
                        "type": str(err.get("type", "value_error")),
                        "loc": [str(part) for part in err.get("loc", ())],
                        "msg": _redact_paths(str(err.get("msg", ""))),
                    }
                    for err in exc.errors()
                ]
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        """Close the ``HTTPException`` detail channel.

        Covers every ``raise HTTPException(...)`` in this file,
        including the intake path, which is not edited here.
        """
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": _redact_detail(exc.detail)},
            headers=exc.headers,
        )


_register_error_handlers()
