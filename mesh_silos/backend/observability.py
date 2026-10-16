"""Lightweight observability primitives for the MESH_SILOS backend.

Three concerns, no external deps:

* :class:`Metrics` — in-memory counter / histogram registry. The
  ``/metrics`` endpoint serves a Prometheus-shaped text dump so the
  same data can be scraped by anything that already speaks the
  format.
* :func:`prometheus_format` — render a :class:`Metrics` snapshot as
  the standard Prometheus text exposition format.
* :class:`RequestTrackerMiddleware` — counts per-endpoint requests,
  latencies, and error rates.

Designed for a single-process MESH_SILOS deployment. Multi-worker setups
should swap this for a Prometheus client with a push gateway.
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable

from mesh_silos import __version__


@dataclass
class _Bucket:
    le: float
    count: int = 0


@dataclass
class Histogram:
    name: str
    help: str
    labelnames: tuple[str, ...] = ()
    buckets: tuple[float, ...] = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
    _bucket_counts: dict[tuple, list[_Bucket]] = field(default_factory=lambda: defaultdict(list))
    _sum: dict[tuple, float] = field(default_factory=lambda: defaultdict(float))
    _count: dict[tuple, int] = field(default_factory=lambda: defaultdict(int))

    def observe(self, value: float, labels: dict | None = None) -> None:
        labels = labels or {}
        key = tuple(labels.get(k, "") for k in self.labelnames)
        if key not in self._bucket_counts:
            self._bucket_counts[key] = [_Bucket(le=b) for b in self.buckets] + [_Bucket(le=float("inf"))]
        # Bucket counts are cumulative Prometheus-style: every bucket
        # <= the observation's value is incremented.
        for b in self._bucket_counts[key]:
            if value <= b.le:
                b.count += 1
        self._sum[key] += value
        self._count[key] += 1

    def render(self) -> Iterable[str]:
        yield f"# HELP {self.name} {self.help}"
        yield f"# TYPE {self.name} histogram"
        for key, buckets in self._bucket_counts.items():
            lbls = ",".join(f'{n}="{v}"' for n, v in zip(self.labelnames, key) if v)
            for b in buckets:
                if lbls:
                    tag = f'{{{lbls},le="{b.le}"}}'
                else:
                    tag = f'{{le="{b.le}"}}'
                yield f"{self.name}_bucket{tag} {b.count}"
            if lbls:
                tag = f"{{{lbls}}}"
            else:
                tag = ""
            yield f"{self.name}_sum{tag} {self._sum[key]:.6f}"
            yield f"{self.name}_count{tag} {self._count[key]}"


@dataclass
class Counter_:
    """A monotonically-increasing counter.

    Named with a trailing underscore so it doesn't shadow
    ``collections.Counter``.
    """

    name: str
    help: str
    labelnames: tuple[str, ...] = ()
    _values: dict[tuple, float] = field(default_factory=lambda: defaultdict(float))

    def inc(self, amount: float = 1.0, labels: dict | None = None) -> None:
        labels = labels or {}
        key = tuple(labels.get(k, "") for k in self.labelnames)
        self._values[key] += amount

    def render(self) -> Iterable[str]:
        yield f"# HELP {self.name} {self.help}"
        yield f"# TYPE {self.name} counter"
        for key, value in self._values.items():
            lbls = ",".join(f'{n}="{v}"' for n, v in zip(self.labelnames, key) if v)
            tag = "" if not lbls else f"{{{lbls}}}"
            yield f"{self.name}_total{tag} {value:.0f}"


@dataclass
class Metrics:
    """Top-level container — owns all named metrics."""

    http_requests_total: Counter_ = field(
        default_factory=lambda: Counter_(
            "mesh_silos_http_requests",
            "Number of HTTP requests handled by the MESH_SILOS backend.",
            ("method", "path", "status"),
        )
    )
    http_request_duration_seconds: Histogram = field(
        default_factory=lambda: Histogram(
            "mesh_silos_http_request_duration_seconds",
            "Latency of HTTP requests handled by the MESH_SILOS backend.",
            ("method", "path"),
        )
    )
    reasoner_calls_total: Counter_ = field(
        default_factory=lambda: Counter_(
            "mesh_silos_reasoner_calls",
            "Number of LLM reasoner invocations and their outcome.",
            ("outcome",),  # hit | miss | error | cache_hit
        )
    )
    connector_open_total: Counter_ = field(
        default_factory=lambda: Counter_(
            "mesh_silos_connector_open",
            "Connector-open outcomes.",
            ("scheme", "outcome"),  # ok | error
        )
    )

    def render(self) -> str:
        out: list[str] = []
        for m in (
            self.http_requests_total,
            self.http_request_duration_seconds,
            self.reasoner_calls_total,
            self.connector_open_total,
        ):
            out.extend(m.render())
        return "\n".join(out) + "\n"


# Module-level singleton.
_metrics = Metrics()


def metrics() -> Metrics:
    return _metrics


class RequestTrackerMiddleware:
    """ASGI middleware that times every request and tags the
    response with ``X-MeshSilos-Request-Id``.

    Increments :data:`metrics().http_requests_total` and observes
    the latency histogram.
    """

    def __init__(self, app) -> None:
        self.app = app
        self._counter = 0
        # Path templates — we strip the obvious dynamic bits so the
        # label cardinality stays bounded.
        self._replacements = (
            ("/intake/", "/intake/<id>/"),
            ("/jobs/", "/jobs/<id>/"),
        )

    def _path_template(self, path: str) -> str:
        for needle, repl in self._replacements:
            if needle in path:
                return path.split(needle, 1)[0] + repl
        return path

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET").upper()
        path = self._path_template(scope.get("path", "/"))
        request_id = f"req-{self._counter:08d}"
        self._counter += 1
        m = metrics()
        t0 = time.perf_counter()
        status_holder = {"status": 500}

        async def send_capture(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = int(message.get("status", 0))
                headers = list(message.get("headers") or [])
                headers.append((b"x-silos-request-id", request_id.encode()))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_capture)
        finally:
            dt = time.perf_counter() - t0
            m.http_requests_total.inc(
                1,
                {
                    "method": method,
                    "path": path,
                    "status": str(status_holder["status"]),
                },
            )
            m.http_request_duration_seconds.observe(
                dt,
                {
                    "method": method,
                    "path": path,
                },
            )


def healthcheck_deep() -> dict:
    """Detailed, actionable status report for ``GET /healthz/deep``.

    v0.6.1: this previously raised ``NameError`` on every call because
    ``__version__`` was never imported, so the endpoint was simply
    broken. It is now both correct and actually useful: an operator
    running this gets told which connector schemes this install can
    open, why an optional one is missing, and whether the LLM is
    available *and, if not, the exact reason plus what to do*.

    Every check degrades gracefully — a failing probe is reported as
    data, never raised, because a health endpoint that 500s cannot be
    used to diagnose the thing that is broken.
    """
    import os
    from pathlib import Path

    checks: dict[str, dict] = {}

    # ---- connectors ----------------------------------------------------
    try:
        from mesh_silos.connectors import registered_schemes, unavailable_schemes

        checks["connectors"] = {
            "ok": len(registered_schemes()) > 0,
            "schemes": registered_schemes(),
            "unavailable": unavailable_schemes(),
        }
    except Exception as e:  # noqa: BLE001 - health must not raise
        checks["connectors"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ---- SQL dialects ---------------------------------------------------
    #
    # A registered scheme and a *usable* dialect are different things.
    # ``sqlalchemy`` is always in ``schemes`` above; whether
    # ``sqlalchemy+trino://`` opens depends on two packages that may not be
    # installed, and before this the operator's only way to find out was to try
    # and read a bare ``NoSuchModuleError``. Reported here so the answer is one
    # request away, and reported as data rather than a failure: a missing driver
    # is a deployment choice, not an unhealthy process.
    try:
        from mesh_silos.connectors.sqlalchemy_connector import (
            dialect_support,
            unavailable_dialects,
        )

        checks["sql_dialects"] = {
            "ok": True,
            "available": sorted(d for d, i in dialect_support().items() if i["available"]),
            "unavailable": unavailable_dialects(),
        }
    except Exception as e:  # noqa: BLE001 - health must not raise
        checks["sql_dialects"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ---- semantic reasoner ---------------------------------------------
    try:
        from mesh_silos.slm.reasoner import SemanticReasoner

        diag = SemanticReasoner().diagnostics()
        checks["llm"] = {
            # The LLM is optional: MESH_SILOS runs fully without it, so an
            # unavailable model is NOT an unhealthy process.
            "ok": True,
            "available": diag["ready"],
            "reason": diag["reason"],
            "hint": diag["hint"],
            "model_present": diag["model_present"],
        }
    except Exception as e:  # noqa: BLE001
        checks["llm"] = {"ok": True, "available": False, "reason": "probe_failed", "hint": f"{type(e).__name__}: {e}"}

    # ---- air-gap posture -----------------------------------------------
    # v0.6.3 audit finding F3: this section reported
    # ``enforced: not $MESH_ALLOW_NETWORK`` — the *intent*, never
    # checked whether a guard was actually installed. It now asks the
    # guard itself and says so when the escape hatch is open.
    from mesh_silos.security.air_gap import air_gap_enforced, escape_hatch, guard_installed

    checks["air_gap"] = {
        "ok": True,
        "enforced": air_gap_enforced(),
        "guard_installed": guard_installed(),
        "escape_hatch": escape_hatch(),
        "MESH_ALLOW_NETWORK": escape_hatch() is not None,
    }

    # ---- filesystem -----------------------------------------------------
    out_dir = Path(os.environ.get("MESH_OUT_DIR", "./out"))
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        writable = os.access(out_dir, os.W_OK)
    except OSError:
        writable = False
    checks["out_dir"] = {
        "ok": writable,
        "path": str(out_dir),
        "writable": writable,
    }

    # ---- auth -----------------------------------------------------------
    auth_db = Path(os.environ.get("MESH_AUTH_DB", "./.silos/auth.sqlite"))
    checks["auth"] = {
        "ok": auth_db.exists(),
        "db": str(auth_db),
        "db_exists": auth_db.exists(),
        "secret_pinned": bool(os.environ.get("MESH_API_SECRET")),
        "note": (
            "MESH_API_SECRET is unset: a random per-process secret is "
            "generated, so every restart invalidates all issued tokens. "
            "Set it for any deployment that must survive a restart."
        )
        if not os.environ.get("MESH_API_SECRET")
        else None,
    }

    # The process is healthy if the things that make it *usable* work.
    # An absent LLM or an absent data dir mount does not make it
    # unhealthy; an unusable connector registry does.
    critical_ok = checks["connectors"]["ok"] and checks["out_dir"]["ok"]

    # ---- encryption at rest ---------------------------------------------
    # Reported, not asserted. "The product encrypts profile payloads" and "this
    # installation encrypts profile payloads" are different claims, and only the
    # second one is checkable from here — a deployment that never provisioned a
    # key is running the cleartext path, and the operator should see that in the
    # monitoring rather than in the DPIA.
    try:
        from mesh_silos.security import at_rest

        state = at_rest.status().to_dict()
        checks["encryption_at_rest"] = {
            "ok": bool(state["enabled"]),
            **state,
        }
    except Exception as e:  # noqa: BLE001 - health must not raise
        checks["encryption_at_rest"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    return {
        "status": "ok" if critical_ok else "degraded",
        "version": __version__,
        "checks": checks,
    }
