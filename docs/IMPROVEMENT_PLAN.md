# Improvement plan — measured, prioritised, honest

**Status:** proposal. Nothing in this document is implemented yet.
**Baseline:** `v0.8.66` (`917260c`).
**Every number below was measured on this machine, on the fixture named. Where a
claim is *not* measured, it says so explicitly.**

> **On the `file:line` references in this document.** They are descriptive of the
> baseline commit and **are expected to drift** the moment any of this is
> implemented. They are *not* compliance citations and they are not load-bearing:
> nothing parses them. The citations that must resolve live in
> `mesh_silos/compliance/*.py` and are enforced by
> `tests/unit/test_compliance_citations_wide.py`, which scans **only** that
> package — `docs/` is deliberately outside its scope. If you are reading this
> after the plan has been executed, treat every line number as "at v0.8.66" and
> locate the symbol by name.

This document exists because "it looks green" is not an assessment. An
assessment is a set of numbers, the mechanism behind each one, and the test that
keeps it from regressing. That is what follows.

---

## 1. Verdict

MESH_SILOS is **not** a prototype with stubs in it. The v0.8.65/v0.8.66 work
removed the placeholders and closed the parallel-artefact-set defect, and there
is now a gate (`tools/_audit_stubs.py`) that fails the build if a stub returns.
That is real, and it is unusual.

What is genuinely weak is different, and it is worth naming precisely:

| Dimension | State | Basis |
|---|---|---|
| Evidence discipline (citations, provenance, no invented claims) | **Strong** | ~30 hand-anchored `path:line` citations, asserted by test; a gate that fails on an unused placeholder |
| Test suite | **Strong on volume, unmeasured on coverage** | 142 files / 27,624 LOC; 1739 collected. `make coverage` exists (`--fail-under=85`) but is **not** part of `make verify` or `tools/ci.py` |
| Correctness at small scale | **Strong** | 1717 passed / 20 skipped / 2 xfailed |
| **Behaviour at scale** | **Weak, and predictably so** | `weave()` on 3 000 tables = **8.16 s** and **108 004 SQL statements** (§2.1–2.3) |
| **API shape** | **Weak** | `/api/silos` and `/api/overview` return the *entire* catalogue — **1 045 KB** measured (§2.4) |
| **Parallelism** | **Nominal, not real** | a 4-thread pool around a connector that holds a global lock — the threads serialise (§2.2) |
| **Structure** | **Weak** | `mesh_silos/backend/app.py` = **3 296 lines**; 30 routes in one file (§2.8) |
| Product completeness (incremental runs, review workflow) | **Unassessed here** | see §5 |

The honest summary: **this is a correct, well-documented program with an
evidence culture that most products never reach, and an execution model that was
never designed for the data volumes the product claims to address.** The gap is
not craft. The gap is that the scale story is asserted in documents and
contradicted by measurements.

Two of the findings below are **defects**, not performance work, and would be
embarrassing in front of an audience (§2.6, §2.7). Those go first.

---

## 2. Findings, with evidence

### 2.1 Profiling issues 4.25 SQL statements per column; 1 suffices

**Measured** (`weave()` on the `warehouse` fixture: 2 SQLite silos, 3 000 tables,
24 000 columns, 66 pairs):

| Stage | Statements | Time |
|---|---|---|
| `assets()` enumeration | 6 002 | 0.992 s |
| metas build | 0 | 0.053 s |
| **profiling** | **102 002** | **≈7.1 s** |
| **total** | **108 004** | **8.159 s** |

102 002 / 24 000 = **4.25 statements per column**, where the data requires 1.

**Mechanism.** `SQLiteConnector.values()` (`connectors/sqlite_connector.py`) issues,
per column:

1. `PRAGMA table_info(<asset>)` — a *per-table* fact, re-read per column.
2. `_natural_order(<asset>)` → `SELECT sql FROM sqlite_master …` — another
   per-table fact, re-read per column.
3. `_natural_order(<asset>)` → `PRAGMA table_info(<asset>)` — the same per-table
   fact, re-read a **second** time.
4. the actual `SELECT <column> FROM <asset> …`.

`_natural_order` was called **24 000 times** with **4.776 s** cumulative — that
single function is more than half the weave. It exists for a real correctness
reason (row order must agree between `values()` and `iter_rows()`), so the fix is
not to delete it; it is to **cache it per (silo, asset)**.

Separately, `_segments()` spends **2.268 s** re-parsing SQL text to decide
`_is_write()`, on all 108 004 statements — a verdict that depends on the
statement *template*, not the call.

**Change.** Per-connection schema cache keyed by asset: columns, primary-key /
rowid ordering, and the computed natural-order clause. Invalidate on connect and
on any DDL the connector itself performs.

**Expected gain.** 102 002 → ~24 000 statements (−77 %). Wall time 8.16 s → the
remaining cost is 24 000 `SELECT`s plus scoring; **≈2–3 s** is the honest
projection. `_natural_order` time collapses to near zero.

**Risk.** Low. The cache holds only facts SQLite will not change underneath a
read-only connection. The correctness requirement (order agreement) is preserved
*because* the cached value is the same value.

**Test that pins it.** A statement-count budget: *"weaving N columns issues ≤ 1.5
statements per column"*, asserted as a number, not a duration. This is the same
technique already used to replace `tools/_measure_weave_budget.py`'s timing test —
count the work, don't time the machine.

---

### 2.2 The 4-thread pool runs behind a global lock

**Measured.** `matching/orchestrator.py:122` —
`ThreadPoolExecutor(max_workers=min(4, len(metas)))` — and `:190`, a **second**
pool hard-coded to `max_workers=4`. On a 16-core machine. Meanwhile every
connector entry point takes `with self._lock:` (`values()` verified at source).

**Mechanism.** 4 workers contend for 1 lock, so the *statements* are serialised
regardless of the pool size. The pool buys nothing on the hot path. `min(4, …)`
is also a hard ceiling unrelated to the host: 4 on a 16-core machine, and 4 on a
2-core laptop.

**Change.** (a) One shared pool, sized from `os.process_cpu_count()` with an
explicit config knob, not a literal. (b) Distinguish *read* concurrency from
*write* concurrency in the connector: the profiling path is read-only, and SQLite
(read-only, WAL) permits concurrent readers. Model it as a read semaphore sized to
the pool, or a connection per worker thread.

**Expected gain.** Up to **4×** where the pool is currently idle-ish, then scales
with cores. Note this composes with §2.1: fix the query count *first*, because
fewer statements under a lock is a smaller denominator, and stacking unmeasured
changes hides the regression in both.

**Risk.** Medium. `sqlite3` + `check_same_thread` semantics, and the same lock
pattern may be load-bearing in the SQLAlchemy connector. This needs its own test:
*"N concurrent `values()` calls overlap"* — otherwise it is a guess.

**Test that pins it.** Assert the pool size is derived from the CPU count (unit),
plus a concurrency test that fails if the connector serialises reads.

---

### 2.3 Two unconfigurable pools and a hard-coded batch size

`max_workers=4` twice, `_CANDIDATE_BATCH` a module constant, `sample_size=256` and
`max_rows_per_column=10_000` in `OrchestratorConfig` but the parallelism not.
**Change:** move all four into `OrchestratorConfig` / CLI, defaulted sensibly.
**Risk:** none. **Test:** config round-trip.

---

### 2.4 `/api/silos` and `/api/overview` ship the whole catalogue

**Measured** (warm, 2 silos / 3 000 tables):

| Route | Payload | Latency | Paged? |
|---|---|---|---|
| `/api/overview` | **1 045.3 KB** | 147.3 ms | **no** |
| `/api/silos` | **1 044.2 KB** | 17.0 ms | **no** |
| `/api/graph` | 3.9 KB | 5.2 ms | no |
| `/api/pairs?limit=50` | 52.6 KB | 4.1 ms | yes |
| `/api/audit` | — | — | yes |
| `/api/jobs`, `/api/compliance`, `/api/artifacts`, `/api/auth/users` | small | — | **no** |

`backend/app.py:940` already admits the shape: *"a 5 000-table silo is ~2.5 MB
uncompressed"*, mitigated only by `GZipMiddleware`. `frontend/app/silos/page.tsx:77`
states the design as fact: *"The whole catalogue is already in memory (one
`/api/silos` response)"*.

**Mechanism.** The route serialises every column of every table of every silo.
Gzip fixes *bandwidth* only: the server still materialises and serialises the full
structure, and the browser still parses 1–2.5 MB of JSON and holds it.

**Change.** Give `/api/silos` and `/api/overview` the same shape `/api/pairs` and
`/api/audit` already have: `limit`/`offset` (or cursor), server-side `q` filter and
`sort`, and a `total` count. Consider a separate compact summary endpoint for the
dashboard so the landing page never needs the catalogue.

**Expected gain.** 1 MB → single-digit KB for the first screen; first meaningful
paint no longer waits on a 1 MB parse.

**Risk.** Medium — it is a public API contract and a frontend change. Do the
server first (additive: `limit` optional, default unchanged), then migrate screens
one at a time, then tighten the default.

**Test that pins it.** A payload-size budget per route, asserted in bytes against
the warehouse fixture. A route that grows past its budget fails the build.

---

### 2.5 `/api/compliance` is O(n) crypto per request — and grows without bound

**Measured.** 0.4 KB body, **132.6 ms** warm. `_compliance_payload`
(`backend/app.py:3106`) calls `_verify_api_signed_log()`, which runs Ed25519
`verify()` over the *whole* API audit chain on **every request**. Measured chain
length in the audit run: **1 202 entries**, and it only grows.

**Mechanism.** A constant-work endpoint was implemented as an unbounded-work
endpoint. At 1 202 entries it is 133 ms; the cost is linear in the log.

**Change.** Cache the verification result against (chain length, file mtime,
anchor state) and recompute only when the chain changes — or maintain the head
incrementally and verify the tail. Publishing `entries`/`anchored` beside the
boolean (already done in v0.8.38) makes a cached answer honest.

**Expected gain.** 133 ms → sub-millisecond for repeat calls; cost decoupled from
log length.

**Risk.** Low-medium: a cache that outlives a tamper is a security defect, so the
invalidation key must include the file's identity, and a test must prove that
appending an entry invalidates it.

**Test that pins it.** *"Verify is not recomputed when the chain is unchanged"* +
*"Verify **is** recomputed after an append/tamper"*. Both, or the cache is unsafe.

---

### 2.6 **DEFECT** — the compliance score reads paths relative to the CWD

**Measured.** `_compliance_payload` computes
`Path("./out/compliance/DPIA.md").exists()` (and the same for `DPA.md`,
`annex_iv.md`, `ens_readiness.md`, `./sbom.json`). Proven: with
`MESH_DATA_ROOT=<tmp>` and a DPIA created at `<tmp>/out/compliance/DPIA.md`, the
payload reports `rgpd_score: 0.71` — the DPIA is **not** credited. The score
depends on where the process happened to be started, not on the project's data
root.

**Mechanism.** `Path("./…")` resolves against `os.getcwd()`. Every other
artefact read in the codebase goes through the project/data root; this one does
not. A service started from `/` or from a unit file with no `WorkingDirectory`
reports a *different* compliance score for the same data.

**Change.** Resolve against the project output directory, exactly as
`/api/artifacts` does via `project.weave_json_path.parent`.

**Expected gain.** Correctness. This is a compliance score that silently lies
depending on launch directory — the exact class of defect §8 of
`docs/ARCHITECTURE.md` was written about.

**Risk.** None to fix; the risk is *not* fixing it.

**Test that pins it.** Run the payload with the CWD deliberately different from
the data root and assert the artefact is credited. Update
`test_compliance_citations_wide.py` / the anchor table if `app.py` lines move.

---

### 2.7 **DEFECT** — `semantic_worker` still materialises O(n²) in memory

**Measured at source.** `matching/workers/semantic_worker.py:218`:
`return [(i, j) for i, j in combinations(range(len(metas)), 2)]` — a **materialised
list**, returned with the comment *"Returned as a deterministic list (not a
generator) so the orchestrator can `list` it once and reuse it."*

At 24 000 columns that is **287 830 001 tuples**. The orchestrator was *already
fixed* to consume candidates lazily and in batches — its comment at
`orchestrator.py:191-198` documents precisely this hazard (50 000 columns →
~1.25e9 tuples). The fix landed in the orchestrator and **missed the worker**,
so the worker still builds the list before the orchestrator can stream it. The
worker's own docstring and the orchestrator's comment now contradict each other.

**Change.** Yield lazily (`iter`/generator), or generate pairs per batch, and let
the coordinator own the budget. Fix the docstring to match.

**Expected gain.** Removes a reachable memory blow-up whenever the semantic worker
is enabled on a wide schema — i.e. exactly when opt-in users turn it on.

**Risk.** Low. Determinism/order must be preserved (the worker promises emission
order); pagination over `combinations` preserves order by construction.

**Test that pins it.** Enable the worker with a wide synthetic meta list under a
memory ceiling and assert no materialisation — count peak pairs allocated, or
assert candidate generation is lazy.

---

### 2.8 Structure

**Measured LOC:**

| Area | Files | LOC |
|---|---|---|
| `mesh_silos/` | 113 | 26 509 |
| ↳ `backend/` | 7 | 4 343 (**`app.py` 3 296**) |
| `frontend/app` + `components` + `lib` | — | 9 905 |
| `tests/` | 142 | 27 624 |
| `tools/` | 48 | 6 614 |

Other large modules: `cli.py` 1 440, `compliance/generators.py` 1 205,
`connectors/sqlalchemy_connector.py` 1 062, `slm/reasoner.py` 1 012,
`backend/auth.py` 962.

`backend/app.py` holds 30 routes **plus** app assembly, middleware, CSP handling,
state, artefact resolution, job wiring and the compliance payload. A 3 296-line
module with the whole HTTP surface in it is not a structure; it is a file that
grew.

**Important nuance, and it changes the fix.** The size is *partly deliberate*.
`app.py:3170-3173` states the convention:

> Registered from a function, at the bottom of the module, on purpose: `docs/` and
> `mesh_silos/compliance/generators.py` cite this file as
> `mesh_silos/backend/app.py:<line>`, so new code goes where it cannot move an
> anchor another document already depends on.

So the monolith is a **defensive response to the citation anchors**, and the cause
is upstream: an append-only file is the only way to keep `path:line` citations
valid. A split is therefore only worth doing *together with* a citation strategy
that survives it. And there is one: cite the **symbol**, not the line —
`mesh_silos/backend/app.py::_redact_detail`, which the test suite already does in
several places (`test_backend_e2e.py` cites `app.py::pairs`,
`test_csp_export_match.py` cites `app.py::_load_csp_script_hashes`). The line
form is the fragile one; the symbol form is what the anchors should move to
first. `generators.py:178` still cites `app.py:2829` by line, and that is the one
that breaks.

**Proposed boundaries (not "refactor"):**

```
backend/
  app.py            assembly + middleware + startup only
  routes/silos.py   /api/silos, /api/silos/{id}
  routes/weave.py   /api/weave, /api/jobs*, /api/pairs, /api/graph
  routes/report.py  /api/overview, /api/compliance, /api/artifacts
  routes/auth.py    /api/auth/*
  compliance_view.py  _compliance_payload + _verify_api_signed_log
  paging.py         one paging/filter/sort helper, used by every list route
```

`routes/*` returning plain payload functions (not imports of the app) keeps the
existing subprocess-level integration tests working unchanged.

**Risk.** Medium, and it is a *sequencing* risk rather than a code risk.
`generators.py:178` cites `app.py:2829` **by line**, so any split re-anchors it,
requiring `generators.py` + `tests/unit/test_compliance_claims.py` +
`tools/_gen_citation_table.py` to be updated **together** (all three must agree,
by construction of the existing tests). Sequence it as:

1. migrate the line-form citation to symbol form (`app.py::<symbol>`) so it
   survives a split;
2. split the module in a commit that only moves code — no behaviour change, so a
   failure is unambiguously a re-anchoring mistake;
3. only then continue with feature work.

Do this *after* the behavioural fixes (§2.1–2.7), not before, so line churn
cannot hide a regression.

---

## 3. What this plan deliberately does not claim

- **A throughput number for a real warehouse.** 3 000 tables is a stress fixture.
  A 20-table deployment is fine today. The finding is that *the break point is
  reachable*, not that the product is slow in every case.
- **Coverage.** Not yet measured (§6, item 3). `make coverage` exists and is not
  wired into `make verify`; I have no percentage to quote and will not invent one.
- **Frontend UX quality.** Not audited. The v0.8.63-era `UPGRADE_AUDIT.md` recorded
  a Silos screen painting one row per column per table per silo with no
  virtualisation; U-02 partially addressed it. **Whether the current UI is
  Power BI-grade is an open question and part of "digno de presentar"** — it is
  scheduled (§6, item 4), not answered.
- **Anything requiring a container runtime.** Docker is uninstalled on this
  machine by user decision, and `tools/_audit_stubs.py` now enforces that no
  executed path needs it. The `Dockerfile` still exists and is unverified here.

---

## 4. Execution order

Each item is one commit that leaves the tree green. After **each**: run the full
gate list, and re-anchor citations if `cli.py` / `core.py` / `backend/app.py`
lines moved.

**Phase 0 — make the work measurable (must precede any optimisation).**
1. Extend `tools/_measure_weave_budget.py` with the two new budgets: SQL
   statements per column, and bytes per API route. Both asserted as numbers.
   Rationale: the existing gate already counts tables and columns; adding
   statements and bytes puts every Tier-1/Tier-2 change under a regression gate
   from the first commit.
2. Wire `make coverage --fail-under=85` into `make verify` so "how much is tested"
   is a number in the build, not a target in a Makefile.

**Phase 1 — defects first (user-visible, small, high-confidence).**
3. §2.6 CWD-relative compliance artefacts. *(correctness)*
4. §2.7 `semantic_worker` O(n²) materialisation. *(correctness)*

**Phase 2 — the measured hot path.**
5. §2.1 per-asset schema cache in `SQLiteConnector` → the 77 % statement cut.
   Re-measure and record before/after in `docs/PERFORMANCE.md`.
6. §2.3 pools and batch size into config; one shared pool sized from the CPU count.
7. §2.2 read-concurrency in the connector, *with its own overlap test*. Only after
   5 and 6, so the effect is attributable.

**Phase 3 — API scale.**
8. §2.5 compliance verification cache + invalidation test.
9. §2.4 paging on `/api/silos` and `/api/overview`, server-side first, then the
   dashboard switches to the compact summary.
10. Repeat/extend the payload budget until every list route is inside it.

**Phase 4 — structure.**
11. Migrate the `app.py` line-form citation in `generators.py` to symbol form.
12. §2.8 split `backend/app.py`; re-anchor citations in the same commit.

**Phase 5 — product.**
13. Coverage number published; frontend/UX audit against a real scale fixture;
    then, and only then, the polish items that audit produces (including the
    outstanding Power BI-grade review workflow from the earlier request).

---

## 5. Definition of done

An item is done when **all** of these hold:

- the change is in product code, not a test-only assertion;
- the budget it affects is asserted as a **number** (statements, bytes, counts),
  not a duration;
- the gate list is green: `_scan_secrets`, `ruff check .`, `bandit`,
  `_smoke_ui`, `ci.py frontend`, `_verify_csp`, `build_ui.py --check`,
  `_measure_weave_budget`, `_audit_stubs`, `pytest tests`;
- the pinned test count is raised in `README.md` **and** `docs/USER_GUIDE.md`;
- compliance citations still resolve (symbol on the cited line);
- `docs/PERFORMANCE.md` carries the measured before/after.

Anything that cannot meet this bar is not scheduled — that is the difference
between this plan and a wish list.

---

## 6. Open items carried into the plan

1. ~~Measure real performance~~ — **done**, §2.1–2.3.
2. ~~Audit for O(n²)/serialisation~~ — **done**, §2.1, §2.2, §2.7.
3. Test coverage + code quality — **partially done**: inventory only (142 files /
   27 624 LOC). **No coverage percentage measured.** Phase 0, item 2.
4. Frontend/UX vs a professional BI standard — **not done.** Phase 5.
5. Real product gaps (incremental weave, review/promote workflow, live warehouse
   connections, i18n in the UI) — **not assessed.** Note: `OrchestratorConfig`
   exposes `use_cache=True` with `cache_path=None`, so the intended caching path is
   **not active by default**; whether that is deliberate is unconfirmed and needs
   a decision, not a guess.
6. This plan's implementation — Phase 0 onward.
