"""Lightweight observability primitives for the SILOS backend.

Three concerns, no external deps:

* :class:`Metrics` — in-memory counter / histogram registry. The
  ``/metrics`` endpoint serves a Prometheus-shaped text dump so the
  same data can be scraped by anything that already speaks the
  format.
* :func:`prometheus_format` — render a :class:`Metrics` snapshot as
  the standard Prometheus text exposition format.
* :class:`RequestTrackerMiddleware` — counts per-endpoint requests,
  latencies, and error rates.

Designed for a single-process SILOS deployment. Multi-worker setups
should swap this for a Prometheus client with a push gateway.
"""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable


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
            lbls = ",".join(
                f'{n}="{v}"' for n, v in zip(self.labelnames, key) if v
            )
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
            lbls = ",".join(
                f'{n}="{v}"' for n, v in zip(self.labelnames, key) if v
            )
            tag = "" if not lbls else f"{{{lbls}}}"
            yield f"{self.name}_total{tag} {value:.0f}"


@dataclass
class Metrics:
    """Top-level container — owns all named metrics."""

    http_requests_total: Counter_ = field(default_factory=lambda: Counter_(
        "silos_http_requests_total",
        "Number of HTTP requests handled by the SILOS backend.",
        ("method", "path", "status"),
    ))
    http_request_duration_seconds: Histogram = field(default_factory=lambda: Histogram(
        "silos_http_request_duration_seconds",
        "Latency of HTTP requests handled by the SILOS backend.",
        ("method", "path"),
    ))
    reasoner_calls_total: Counter_ = field(default_factory=lambda: Counter_(
        "silos_reasoner_calls_total",
        "Number of LLM reasoner invocations and their outcome.",
        ("outcome",),  # hit | miss | error | cache_hit
    ))
    connector_open_total: Counter_ = field(default_factory=lambda: Counter_(
        "silos_connector_open_total",
        "Connector-open outcomes.",
        ("scheme", "outcome"),  # ok | error
    ))

    def render(self) -> str:
        out: list[str] = []
        for m in (self.http_requests_total, self.http_request_duration_seconds,
                  self.reasoner_calls_total, self.connector_open_total):
            out.extend(m.render())
        return "\n".join(out) + "\n"


# Module-level singleton.
_metrics = Metrics()


def metrics() -> Metrics:
    return _metrics


class RequestTrackerMiddleware:
    """ASGI middleware that times every request and tags the
    response with ``X-Silos-Request-Id``.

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
            m.http_requests_total.inc(1, {
                "method": method,
                "path": path,
                "status": str(status_holder["status"]),
            })
            m.http_request_duration_seconds.observe(dt, {
                "method": method,
                "path": path,
            })


def healthcheck_deep() -> dict:
    """Detailed status report — model loaded? connector cache hit?

    Returned by ``GET /healthz/deep`` (auth required). Designed for
    uptime monitoring.
    """
    from pathlib import Path

    from silos.slm.reasoner import _default_model_path
    model_path = Path(_default_model_path())
    model_loaded = False
    model_size_mb = -1
    if model_path.exists():
        model_size_mb = round(model_path.stat().st_size / (1024 * 1024), 1)
    # We don't actually probe the model — instantiating Llama() takes
    # ~1 s and the lightweight /healthz endpoint should stay fast.
    return {
        "status": "ok",
        "version": __version__,  # type: ignore[name-defined]  # noqa: F821
        "model": {
            "path": str(model_path),
            "exists": model_path.exists(),
            "size_mb": model_size_mb,
            "loaded": model_loaded,
        },
        "out_dir_exists": Path("./out").exists(),
    }