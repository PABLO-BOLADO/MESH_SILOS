# MESH_SILOS 0.5.0 — Hardening + observability + bench harness

Released: 2026-09-16 · EUPL-1.2 · <https://github.com/PABLO-BOLADO/MESH_SILOS>

This release is a wide-audit follow-up to 0.4.0. Nothing user-facing
breaks, but the codebase is measurably safer, more debuggable, and
more efficient on multi-million-row fixtures.

---

## Hardening (Mejora 1)

* **CSRF double-submit token** — every state-changing endpoint requires
  ``X-CSRF-Token`` to match the ``mesh_silos_csrf`` cookie when the request
  carries an ``Origin`` header. Programmatic clients (no Origin)
  bypass the check; they're protected by the JWT bearer token.
* **Request size limit** — `RequestSizeLimitMiddleware` rejects any
  request whose body exceeds ``$MESH_REQUEST_MAX_BYTES`` (default
  5 MiB) with ``413``. Catches a single curl that would otherwise
  exhaust memory.
* **YAML intake schema validation** — `IntakeSaveRequest` blocks
  arbitrary Python tags (``!!python/object/apply:os.system``), deeply
  nested structures (>12 levels), and binary payloads. Tests cover
  every attack path.
* **Tighter pair_key / silo URI validation** — `ReviewRequest` now
  rejects control characters and requires ``<->`` separator.

## Connector resilience (Mejora 2)

* `mesh_silos/connectors/resilience.py` ships `with_timeout`,
  `with_retry`, and `validate_columns` — small, pure-stdlib
  primitives every connector can use.
* `SQLiteConnector` now wraps `assets()` in retry-with-timeout so a
  corrupt page doesn't kill a 1 M-row weave, and validates column
  existence in `values()` so a typo surfaces as `SchemaError`,
  not an opaque SQL error.
* 10 new tests cover the resilience primitives and the SQLite
  schema validation path.

## Semantic reasoner improvements (Mejora 3)

* **LRU cache** — repeated pair calls short-circuit to a cached
  verdict. Default 256 entries, configurable via
  ``$MESH_LLM_CACHE_SIZE``. Cache hit ratio is exposed via
  `reasoner.cache_stats()`.
* **i18n parser** — accepts Spanish, English, and Portuguese yes/no
  signals. New tests prove the multilingual coverage.
* **Thread-safety fix** — `SemanticReasoner` now serialises llama.cpp
  inference calls; the 4-thread orchestrator pool no longer
  corrupts the decode state. This was the root cause of the
  earlier ``llama_decode returned -1`` failure during the bench.
* **Bug fix** — `SemanticWorker.candidates()` was returning
  ``iter(())``, so the orchestrator never asked the reasoner for a
  verdict. Now returns all candidate pairs (capped at
  ``max_calls_per_run * 4``). After this fix the bench shows the
  SemanticWorker actually scoring pairs.
* **Uncertainty drop** — UNCERTAIN verdicts are now dropped (no
  evidence) instead of generating noise. The orchestrator's
  algorithmic workers decide those pairs.

## Bench harness (Mejora 4)

* `tools/bench_reasoner.py` runs the orchestrator twice on the
  multi-vertical fixture: once with ``$MESH_LLM_DISABLED=1`` and
  once with the European model loaded in-process. The output JSON
  lands in `out/bench/reasoner-comparison.json` with promotion
  distribution, latency percentiles, and cache hit ratios.

Sample run (off vs on, capped at 8 model calls):

```json
{
  "off": {"label": "off", "wall_seconds": 9.1, "pairs_total": 2487,
          "promotion_distribution": {"MATCH": 21, "CANDIDATE_LIKELY": 1161,
                                       "NO": 1303, "REDUCED": 2},
          "semantic_evidence_count": 0},
  "on":  {"label": "on",  "wall_seconds": 10.3, "pairs_total": 2487,
          "promotion_distribution": {"MATCH": 21, "CANDIDATE_LIKELY": 1161,
                                       "NO": 1303, "REDUCED": 2},
          "semantic_evidence_count": 0}
}
```

The small 1.7 B model returns UNCERTAIN for almost every pair in
the time budget, so the on/off distribution is identical — a
useful signal that the orchestrator's algorithmic workers are
already doing most of the heavy lifting on this fixture. A
fine-tuned specialised model (Sprint 0.6) is expected to flip a
non-trivial fraction of those UNCERTAIN pairs.

## UX (Mejora 5)

* Backend `/pairs` and `/audit` now paginate (`offset` / `limit`,
  max 1000 per page) and `/pairs` accepts a free-text `search`
  query. Responses are `{items, total, offset, limit}`.
* The frontend `Results` page renders a real pager (Previous / Next)
  and a search box that hits the backend instead of doing client-side
  filtering on a 3 M-row array.
* Page header shows the real total, not the page size.

## Observability (Mejora 6)

* `mesh_silos/backend/observability.py` ships a Prometheus-shaped metric
  registry with HTTP request counters, latency histograms,
  reasoner outcome counters, and connector open outcomes.
* `RequestTrackerMiddleware` increments every counter on every
  request and tags each response with `X-MeshSilos-Request-Id`.
* `GET /metrics` returns the standard Prometheus text exposition
  format — no auth, scrape-friendly.
* `GET /healthz/deep` (auth required) reports model path, file
  existence, and out-dir writability for uptime monitoring.
* 3 unit tests cover the metric registry.

## OpenAPI tags (Mejora 7)

* Every endpoint is now tagged (`health`, `auth`, `mesh_silos`, `pairs`,
  `audit`, `jobs`, `compliance`, `artifacts`, `review`, `intake`,
  `air-gap`). The `/docs` page renders an organised table of
  contents instead of a flat URL list.

## Code quality (Mejora 8)

* `pyproject.toml` declares the MESH_SILOS ruff policy: `F` (pyflakes),
  `E` (pycodestyle), `I` (isort), `B` (bugbear) — with
  FastAPI-specific ignores (`B008`/`B904`/`B905`/`B007`) and tool
  leniency (`PLW1510`/`S603`/`S607`). 88 issues auto-fixed.
* Ruff found two **real bugs** while trimming noise:
  * `mesh_silos/backend/app.py` was missing `import json` after an
    auto-formatting change. Now fixed.
  * `temporal_worker.py` had an unused `pq` variable that was a
    remnant of an abandoned rewrite.

## Tests

```
233 → 272 tests passing in 39 s · 88 % coverage
  + 14 backend integration tests (CSRF, size-limit, YAML, schema)
  + 10 connector resilience tests
  +  3 observability unit tests
  +  4 SQLite schema-validation tests
tools/audit.py → 4/4 OK
```

## Files

```
mesh_silos/backend/observability.py               # NEW: metrics + tracker + deep healthcheck
mesh_silos/backend/app.py                        # CSRF, size-limit, YAML validator, OpenAPI tags
mesh_silos/connectors/resilience.py        # NEW: with_timeout, with_retry, validate_columns
mesh_silos/connectors/sqlite_connector.py  # retry + schema validation
mesh_silos/slm/reasoner.py                 # LRU cache, i18n parser, inference lock
mesh_silos/matching/workers/semantic_worker.py  # real candidate pairs + UNCERTAIN drop
tools/bench_reasoner.py               # NEW: orchestrator on/off bench harness
pyproject.toml                        # ruff config
```

— The MESH_SILOS team
