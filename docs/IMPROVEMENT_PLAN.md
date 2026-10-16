# Improvement plan — measured, prioritised, honest

**Status:** **in progress.** Phases 0–3, Phase 4 item 11 and the extractable half of
Phase 4 are implemented, as is Phase 5 except its product feature (blocked on a
decision, not on work). See §7 for what landed, what was measured-and-declined,
and what was deliberately not done.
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
| --- | --- | --- |
| Evidence discipline (citations, provenance, no invented claims) | **Strong** | ~30 hand-anchored `path:line` citations, asserted by test; a gate that fails on an unused placeholder |
| Test suite | **Strong on volume; 82 % measured, distribution uneven** | 142 files / 27,624 LOC; 1739 collected. `make coverage` exists with `--fail-under=85` and **would fail today** (§2.10) |
| Correctness at small scale | **Strong** | 1717 passed / 20 skipped / 2 xfailed |
| **Behaviour at scale** | **Weak, and predictably so** | `weave()` on 3 000 tables = **8.16 s** and **108 004 SQL statements** (§2.1–2.3). *Phase 2 fixed the statement count: 4.25 → 1.13 per column, 8.16 s → ~7 s. §2.2 was measured and declined.* |
| **API shape** | **Fixed (Phase 3)** | `/api/silos` and `/api/overview` return summaries now — **0.4 KB** and **1.6 KB** where they were **1 045 KB**; the catalogue is paged at `/api/silos/{name}/assets` (§2.4) |
| **Parallelism** | **Nominal, not real** | a 4-thread pool around a connector that holds a global lock — the threads serialise (§2.2). *Measured: the pool is net-negative; the cap is now 4 derived from the host. §2.2 declined.* |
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
| --- | --- | --- |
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

### §2.2 The 4-thread pool runs behind a global lock

> **Closed as measured-and-declined (Phase 2).** The curve is in
> `docs/PERFORMANCE.md`: the weave is fastest *single-threaded* on the warehouse
> axis (0.665 s at 1 thread vs 0.935 s at 16), so the connector lock is not what
> bounds it — the GIL is. Rewriting a concurrent read path through a module that
> enforces read-only in four layers, for a gain the measurement says is not
> there, was declined. The pool size itself was still wrong to hard-code; see
> §2.3.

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

### §2.4 `/api/silos` and `/api/overview` ship the whole catalogue

> **Closed (Phase 3).** Both now return a **summary** per silo, and the
> catalogue has its own paged route `GET /api/silos/{name}/assets`. Measured at
> 600 tables: `/api/silos` 211.6 KB → **0.4 KB**, `/api/overview` 212.8 KB →
> **1.6 KB**, and a 50-asset catalogue page is 17.7 KB. Paging is over **assets,
> not silos** — see §7 for why the first design was retired by the measurement.

**Measured** (warm, 2 silos / 3 000 tables):

| Route | Payload | Latency | Paged? |
| --- | --- | --- | --- |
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

### §2.5 `/api/compliance` is O(n) crypto per request — and grows without bound

> **Closed (Phase 3).** The verification is cached on the chain file's identity
> (path, size, mtime_ns, anchor) and invalidated when any of those change; both
> directions are asserted in `tests/integration/test_compliance_verify_cache.py`,
> because a cache that outlives a tamper is a security defect rather than a bug.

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

### 2.6 **DEFECT** — artefact paths resolve against the CWD, not the data root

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

**Review — it is not one site, it is four, and two of them are not cosmetic.**
Grepping the package for `Path("./…)` rather than only the line I first found
gives the real extent:

| Site | What it decides | Severity |
| --- | --- | --- |
| `app.py:3141-3145` `_compliance_payload` | the published **compliance score** and its five artefact flags | high — a number shown to a reader |
| `app.py:1612` `_allowed_data_roots()` | the fallback **authorisation** root when neither `MESH_DATA_ROOTS` nor `MESH_DATA_ROOT` is set | high — an access-control decision |
| `app.py:2516` `download_compliance_doc` | serves `DPIA.md` / `DPA.md` | medium — a download that 404s or resolves elsewhere |
| `slm/train/qlora.py:22-23`, `slm/train/merge.py:63-66` | training input/output defaults | low — CLI-overridable |

The second row changes the risk assessment. `_allowed_data_roots()` falls back to
`Path("./data").resolve()`, and `_is_within()` immediately below uses those roots
to accept or reject a local silo path — so **which directories a silo may be
registered from depends on the launch directory**. That is an authorisation
boundary decided by `os.getcwd()`. With `MESH_DATA_ROOT` set (the documented
deployment) it is inert; with it unset, the trust boundary moves with the caller's
working directory.

A fifth, smaller defect sits at `app.py:2514-2516`: the guard tests
`doc_name.upper() not in {"DPIA.MD", "DPA.MD"}` but the path is then built from
the **raw** `doc_name`. So `dpia.md` passes the guard and is used verbatim — which
resolves on a case-insensitive filesystem (Windows) and 404s on Linux for the
same input. The guard and the use must agree on the same string.

**Change.** One helper — resolve relative artefact paths against the project
output directory, as `/api/artifacts` already does via
`project.weave_json_path.parent` — applied to all four sites. For
`_allowed_data_roots()` the fallback should be an explicit "not configured" error
rather than the CWD.

**Expected gain.** Correctness at four sites, including one authorisation
boundary. This is the class of defect §8 of `docs/ARCHITECTURE.md` was written
about: a value that is right in the developer's shell and wrong in a service.

**Risk.** None to fix; the risk is *not* fixing it. One behaviour change to call
out explicitly: turning the unconfigured data-root case into an error could
reject a workflow that currently "works" by accident. That must be a deliberate,
documented decision with a test — not a silent tightening.

**Test that pins it.** Run each of the four paths with the CWD deliberately
different from the data root and assert resolution comes from the data root.
Re-anchor the `app.py` citations in the same commit if lines move.

---

### 2.7 **DEFECT** — `semantic_worker` materialises O(n²); its three siblings do not

**Measured at source.** `matching/workers/semantic_worker.py:218`:
`return [(i, j) for i, j in combinations(range(len(metas)), 2)]` — a **materialised
list**, returned with the comment *"Returned as a deterministic list (not a
generator) so the orchestrator can `list` it once and reuse it."*

At 24 000 columns that is **287 830 001 tuples**.

**Review — this is an outlier, and the docstring's justification is stale.** Every
other worker already does it correctly, as a generator:

| Worker | `candidates` |
| --- | --- |
| `EmbeddingWorker` (`embedding_worker.py:143-145`) | nested `for`, then `yield i, j` |
| `IdentifierWorker` (`identifier_worker.py:54-56`) | `yield` from `pairs_with_equal_key` |
| `SemanticWorker` (`semantic_worker.py:218`) | **`return [...]`** — the only one |

The justification in its docstring — "so the orchestrator can `list` it once and
reuse it" — **describes the old orchestrator**. That orchestrator was since
changed to stream candidates lazily in batches, and its own comment
(`orchestrator.py:191-198`) documents this exact hazard: *"`list(w.candidates(metas))`
materialised every pair before scoring any of them, which is O(columns²) in
memory — on a 50 000-column warehouse that is ~1.25e9 tuples and the process
never survives it."* So the orchestrator now defends itself against a list, and the
worker still hands it one. The two comments contradict each other on the page.

**The fix is safe, and that is checkable rather than assumed.** Every caller:

- **Product code: exactly one.** `orchestrator.py:200` — `for ij in w.candidates(metas):`
  — already iterates; a generator is compatible.
- **Tests: 14 call sites**, every one wrapped in `list(...)` or `set(...)`
  (`test_candidate_soundness.py`, `test_embedding_worker.py`,
  `test_framework_worker.py`, `test_matching.py`, `test_matching_workers_extra.py`,
  `test_lateral_gating.py`). All accept any iterable.

So the change is `return [...]` → `yield`, plus a docstring correction. No caller
changes, product or test.

**Change.** Yield lazily (nested loop, or `yield from combinations(...)`), matching
the other three workers, and rewrite the docstring — it currently asserts the
opposite of what the orchestrator requires.

**Expected gain.** Removes a reachable memory blow-up whenever the semantic worker
is enabled on a wide schema — i.e. exactly when an opt-in user turns it on — and
removes the last disagreement between two comments on the same data path.

**Risk.** Low. The only product caller already streams and all 14 test call sites
already coerce to `list`/`set`. Emission order must stay as documented, which
`combinations` preserves by construction.

**Test that pins it.** Assert laziness: with a large `metas` list, the value
returned by `candidates()` must not be a `list` (and consuming one item must not
allocate the full pair space).

---

### 2.8 Structure

**Measured LOC:**

| Area | Files | LOC |
| --- | --- | --- |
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

### 2.9 Frontend: the measured surface, and what "Power BI-grade" has to mean

This is the audit that was missing. Measured on the current tree:

| Metric | Value |
| --- | --- |
| Routes (`app/**/page.tsx`) | **12** |
| Static export | **118 files, 2.64 MB** |
| Largest chunks | 520 KB, 224 KB, 185 KB, 156 KB, 110 KB |
| Components / `lib` modules | 32 / 7 |
| Biggest sources | pages at 659 / 589 / 546 / 497 lines; `api.ts` 490; `evidence-map.tsx` 464; `sidebar.tsx` 463; `table-graph-map.tsx` 381 |
| List virtualisation | **none** (no `react-window`, `react-virtual`, `virtuoso`, `@tanstack/react-virtual`) |

**What U-02 actually fixed — verified, and it should be said plainly.**
`frontend/app/silos/page.tsx` *does* page the catalogue: `CATALOGUE_PAGE` + `slice`

- a literal "showing *N* of *M* columns" counter (lines 141, 451-453), asset cards
cap at `ASSETS_PER_CARD` (8) behind a toggle, and each card renders
`columns.slice(0, 12)` (line 336). The old finding — one `<TableRow>` per column
per table per silo, 150 000 rows — **is fixed**, and the DOM is bounded. Re-listing
it as open debt would be wrong.

**What is still wrong, and it is a data problem rather than a rendering one.**
`catalogueRows` is a `React.useMemo` over the **entire** `silos.data` array
(line 121), and `catalogueFilter` is applied client-side (line 99). So the browser
receives the full catalogue (measured **1 045 KB**, §2.4), **materialises a row
object for every column in it**, and then displays 50. Paging bounds the DOM but
neither the payload nor the parse. A server-side `limit` / `q` / `sort` on
`/api/silos` is therefore the same fix seen from the other end — and it is the
single change that makes this screen behave at warehouse scale.

**What "Power BI-grade" therefore requires, concretely** — so the phrase stops
being a mood and becomes a checklist:

1. **Server-driven paging/filter/sort for the catalogue**, so first paint never
   depends on payload size (§2.4). This is the load-bearing item.
2. **A scale fixture for the UI.** The backend has `fixtures/warehouse/`; the
   frontend has no equivalent, so nobody has loaded this UI against 3 000 tables.
   Without it, "it feels fine" means "I tried it with 20 tables".
3. **A per-route performance budget. Done, and the premise was wrong.**
   The plan assumed the 520 KB cytoscape chunk was a shared cost to be split.
   Measured: it is referenced by **one** HTML file, `out/map/index.html` — Next's
   per-route code splitting already did it. What the measurement found instead
   is the number nobody had: **every route pulls 262–303 KB gzipped of JS before
   it is interactive**, roughly twice the largest single chunk the plan had been
   quoting. Both are now measured and gated by
   `tools/_measure_ui_budget.py`, including a confinement assertion so a future
   import cannot pull the graph engine into the shared layout.
4. **The outstanding product feature** from the earlier request: transition /
   conversion tables and a review workflow that feels like a BI tool rather than a
   form. Direction editing landed in v0.8.63; this is the rest of it. **Item 4
   needs the user's decision on semantics before it is scheduled** — items 1–3 are
   engineering with numbers attached and can start immediately.

---

### 2.10 Test coverage — 82 %, and the existing gate would fail

**Measured** (`coverage run --source=mesh_silos -m pytest tests -q`; 1717 passed /
20 skipped / 2 xfailed / 536 subtests, in 105.84 s):

```
TOTAL   9439 statements   1702 missed   82%
Coverage failure: total of 82 is less than fail-under=85
```

Two things follow, and the second is the interesting one.

**`make coverage` fails today.** Its `--fail-under=85` was set for a suite that has
never been run through it — the target is in neither `make verify` nor
`tools/ci.py`, so nobody noticed it cannot pass. Wiring coverage into the gate list
(Phase 0) is therefore **not** a one-line change: either coverage rises to 85, or
the threshold is set to the measured truth and **ratcheted** upward from there.
Quietly lowering 85 → 80 would be exactly the goalpost move this project's gates
exist to prevent, so the decision has to be explicit and written down.

**The aggregate hides the real distribution, which is the actual finding.**

| Area | Statements | Coverage | Note |
| --- | --- | --- | --- |
| `slm/train/merge.py` | 128 | **0 %** | adapter merge |
| `slm/train/hf2gguf.py` | 113 | **0 %** | GGUF conversion |
| `slm/train/qlora.py` | 72 | **0 %** | training |
| `slm/train/cli.py` | 57 | **0 %** | training CLI |
| `serve.py` | 14 | **0 %** | uvicorn launcher |
| **`slm/reasoner.py`** | **317** | **81 %** | 61 statements missed — the LLM core |
| `profilers/cache.py` | 79 | 77 % | |
| `workers/distribution_worker.py` | 56 | 77 % | |
| `security/air_gap.py` | 188 | 87 % | 25 missed |
| `profilers/streaming.py` | 58 | 88 % | |

**The whole `slm/train/` package — 370 statements — is at 0 %, and it is an absence
of tests rather than a skip.** The distinction matters and is checkable:
`tests/unit/test_slm_train.py` imports **only** `mesh_silos.slm.train.dataset`, whose
`dataset.py` is consequently at **100 %** (65 statements). Nothing imports
`qlora.py`, `merge.py`, `hf2gguf.py` or `cli.py`. So there is no test that runs when
torch is installed — installing `[train]` on a GPU host would not execute a single
assertion over the training code. The torch-free half is tested; the half that
actually trains, converts and merges is not tested at all. `[train]` is an optional
extra (`pyproject.toml:160`, torch not installed here), and **this plan does not
assume the training path works.**

The largest miss in *reachable* code is `slm/reasoner.py` — **317 statements at
81 %**, i.e. the LLM core that the semantic worker depends on. That is the place to
look before adding coverage anywhere else.

**Change.** (a) Decide the threshold explicitly — raise coverage, or ratchet at the
measured value with an upward-only rule. (b) Add
`coverage report --fail-under=N` to `make verify` + `tools/ci.py`. (c) Record in
`docs/PERFORMANCE.md` what is **not** covered and why (the `train` extra), so "82 %"
is not read as "82 % of everything works".

**Decision taken (Phase 0), recorded here so it is not re-litigated silently:**
the floor is **81**, enforced by `COVERAGE_MIN` in the `Makefile` and
`COVERAGE_MIN` in `tools/ci.py`, and it is a one-way ratchet — it moves up when
coverage rises and never down. The 85 was not achievable because
`slm/train/`'s 370 statements are exercised by no test; a threshold that nothing
invokes and cannot pass is worse than a lower one that is enforced. The reason is
written next to the constant in both places, not only here.

**Correction, found while writing `docs/PRODUCT_AUDIT.md` (v0.8.67).** The
`.coveragerc` that shipped alongside this section did not do what it said. Every
path in its `omit` list was prefixed `silos/` — the package name from before the
v0.8.62 rename to `mesh_silos` — and coverage matches those literally, so **not one
exclusion applied**. Two consequences, both invisible in the number that was being
quoted:

- The 82 % above was measured with no exclusions active, while the config claimed
  to have excluded the training path and the external-warehouse connectors. That is
  why re-measuring the same tree later gave 9 523 and then 9 816 statements for the
  same 82 %: the identity of the denominator had been drifting between runs.
- `fail_under = 85` was written for the configuration the file *intended*. With the
  intended exclusions applied the figure is **84.5 %**. So the "85 is not
  achievable" conclusion above was reached through a config that was inert — the
  right conclusion for the wrong reason, which is the failure mode this whole plan
  is about.

Fixing the prefix was the obvious repair and it is **not** the one taken. Every
module the list wanted to omit — `qlora.py`, `merge.py`, `cli.py` — **imports
cleanly in this environment** (measured, by importing them; the torch calls are
inside function bodies). So they are *untested*, not *untestable*, and omitting
untested-but-testable code raises the headline figure without adding an assertion.
`omit` is therefore gone entirely, `fail_under` is gone with it (the floor has one
home, `COVERAGE_MIN`), and the measured state was:

```
TOTAL   9816 statements   1722 missed   82%
```

with `slm/train/` — 483 statements, counting `hf2gguf.py` which the old list never
mentioned — at 0 % in plain sight. 85 stays out of reach until that path has tests
rather than an exemption, and the gap is now attributable rather than mysterious.

**Raised again, same day, in the other direction.** The sentence above assumed the
0 % would stand until a GPU appeared. It did not have to: every heavy import in
`slm/train/` is inside a function body, so the config containers, the chat
template, the HF→GGUF tensor mapping, the argument wiring and the failure paths are
all reachable on a CPU. With those tested, and `train dataset` exercised end to
end, the measured state is **9 897 statements / 1 624 missed / 84 %** and the floor
moved **81 → 83** — the ratchet doing what it exists for. The remaining gap is
`train_qlora` and `merge_lora`, which need a GPU to execute a single line, and
`docs/FINE_TUNE.md` now opens with a table saying exactly that.

One more thing surfaced in the same file after that raise: the report options
(`show_missing`, `skip_empty`, `exclude_lines`) were sitting under `[run]`, where
coverage ignores them with a warning printed on **every run** that nobody read — so
the `pragma: no cover` exclusions had never applied either. Same defect as the
stale prefix, one level down.

**Expected gain.** A number that cannot regress, and a precise statement of what is
untested instead of an aggregate that flatters.

**Risk.** Low for the gate itself. The real risk is publishing 82 % as a quality
claim without (c). The `.coveragerc` defect adds a second risk worth naming: a gate
can be **present and inert at the same time**, and the only way to tell is to make
the tool's output disagree with the document.

**Test that pins it.** The ratchet: a commit that lowers total coverage fails.

---

## 3. What this plan deliberately does not claim

- **A throughput number for a real warehouse.** 3 000 tables is a stress fixture.
  A 20-table deployment is fine today. The finding is that *the break point is
  reachable*, not that the product is slow in every case.
- **Coverage as a *quality* claim.** Measured: **82 %** (§2.10), and the graded
  distribution matters more than the average. `slm/train/` is at 0 % **because no
  test imports it** — not because a test skips; installing the `train` extra would
  not execute one assertion over it. The LLM core (`slm/reasoner.py`) is 81 %. This
  plan does **not** claim that 82 % means 82 % of the product works.
- **Frontend UX quality — now audited.** See §2.9: 12 routes, 2.64 MB export, no
  virtualisation, catalogue built client-side from the full payload. The finding
  the old `UPGRADE_AUDIT.md` recorded **is** fixed (U-02 pages it); a different,
  measured problem remains. "Power BI-grade" is converted into four concrete
  requirements there, of which item 4 is **not** answered and needs a decision.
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
2. Wire coverage into the gate list — **but note it cannot pass as `make coverage`
   is written today.** Measured: total is **82 %** and the target's own
   `--fail-under=85` therefore fails (§2.10). So this item is a decision before it
   is a change: either raise coverage to 85, or set the threshold to the measured
   value and **ratchet** it upward only. Then add
   `coverage report --fail-under=N` to `make verify` and to `tools/ci.py`.
   **Environment note, hit while measuring:** the venv is uv-managed and has **no
   `pip`** — `python -m pip install coverage` dies with `No module named pip`.
   Install with `uv pip install --python .venv\Scripts\python.exe coverage`.
   `make coverage`'s own first line *is* a `pip install`, so the target fails on
   this machine for the same reason; that is a second, smaller fix inside it.

**Phase 1 — fix the two defects (user-visible, small, provably safe).**

Both are wrong behaviour rather than slow behaviour, and for both the blast radius
has been reviewed and is small. They go before any optimisation.

1. **§2.6 — stop resolving artefact paths against `os.getcwd()`.** All four sites,
   not just the one:
   - `app.py:3141-3145` `_compliance_payload` → project output dir (the score);
   - `app.py:1612` `_allowed_data_roots()` fallback → explicit error instead of
     `./data` (the authorisation boundary);
   - `app.py:2516` `download_compliance_doc` → project output dir, **and** make the
     guard and the path use the same string (the `dpia.md` case bug);
   - `slm/train/{qlora,merge}.py` defaults → resolve from the data root.
   One helper, used by all four. Test: each path, with CWD ≠ data root.
2. **§2.7 — make `SemanticWorker.candidates` lazy.** `return [...]` → `yield from`,
   matching `EmbeddingWorker` and `IdentifierWorker`, and correct the docstring that
   still describes the old orchestrator. No caller changes: the only product caller
   (`orchestrator.py:200`) already iterates, and all 14 test call sites already
   coerce to `list`/`set`. Test: assert `candidates()` is lazy.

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

**Phase 5 — product (the "digno de presentar" work).**

In the order set by §2.9, so each item is checkable:

 1. Server-driven paging / filter / sort for the catalogue, so `catalogueRows`
    stops being built over the whole payload (§2.4 + §2.9).
 2. Build the frontend scale fixture and load the UI against 3 000 tables; record
    what breaks. This is the measurement that earns the right to claim UX quality.
 3. Route-split the 520 KB cytoscape chunk and state a per-route byte budget,
    gated like the API budgets from Phase 0.
 4. Publish the coverage number and the frontend budgets in `docs/PERFORMANCE.md`
    beside the backend ones, so every claim in this plan has one home.
 5. The product feature from §2.9 item 4 (transition/conversion tables + review
    workflow). **Blocked on a user decision about semantics** — not scheduled
    until that decision exists.

---

## 5. Definition of done

An item is done when **all** of these hold:

- the change is in product code, not a test-only assertion;
- the budget it affects is asserted as a **number** (statements, bytes, counts),
  not a duration;
- the gate list is green: `_scan_secrets`, `ruff check .`, `bandit`,
  `_smoke_ui`, `ci.py frontend`, `_verify_csp`, `build_ui.py --check`,
  `_measure_weave_budget`, `_audit_stubs`, `pytest tests`;
- for the Phase 0 additions: the new statements-per-column, bytes-per-route and
  coverage gates are green **and** `make verify` runs them, so the check is not
  optional for the next person;
- the pinned test count is raised in `README.md` **and** `docs/USER_GUIDE.md`;
- compliance citations still resolve (symbol on the cited line);
- `docs/PERFORMANCE.md` carries the measured before/after.

Anything that cannot meet this bar is not scheduled — that is the difference
between this plan and a wish list.

---

## 6. Open items carried into the plan

1. ~~Measure real performance~~ — **done**, §2.1–2.3.
2. ~~Audit for O(n²)/serialisation~~ — **done**, §2.1, §2.2, §2.7.
3. Test coverage + code quality — **measured**: **82 %** overall, `slm/train/`
   **0 %**, `slm/reasoner.py` 81 % (§2.10). The threshold decision is taken and the
   gate is wired (Phase 0, done).
4. Frontend/UX vs a professional BI standard — **audited** (§2.9) and **partly
   implemented** (Phase 5, done): the catalogue is server-paged, per-route JS is
   measured and gated. The Power BI-grade review/promote workflow is the one item
   still open, and it is blocked on a semantics decision, not on work.
5. Real product gaps (incremental weave, review/promote workflow, live warehouse
   connections, i18n in the UI) — **assessed and numbered** in §2.9 and
   `docs/PRODUCT_AUDIT.md` §4. Incremental weave and the review workflow are open;
   `OrchestratorConfig.use_cache=True` with `cache_path=None` is confirmed to leave
   the signature cache **inactive by default** — recorded as a finding with a
   decision needed, and it is item 4 in the audit's leverage list.
6. ~~This plan's implementation — Phase 0 onward.~~ — **done.** Phases 0–5
   landed in seven commits (`1dbec42` … `3a9d5e6`), each with the measurement that
   justifies it in §7 below. Two of the plan's hypotheses were retired by their own
   measurements rather than implemented (§2.2, §2.9 item 3), one defect was found
   inside the plan's own coverage config (§7, "Findings discovered while
   implementing"), and the resulting product audit is `docs/PRODUCT_AUDIT.md`.
   What remains open is enumerated in that document's §4, ranked by leverage.

---

## 7. Implementation log

Kept here, next to the analysis, so the plan and what actually happened cannot
drift apart. Deviations from the plan are recorded as deviations, not quietly.

### Phase 4 item 11 — done first, because it unblocks the rest

The claim register cited `mesh_silos/backend/app.py:2829` by line, and `app.py:3170`
records that this is why the module is append-only. That anchor is now
`mesh_silos/backend/app.py::save_intake` — line-independent, and verified against
the *definitions* in the file rather than against a line number, so it cannot rot
when `app.py` is edited (which Phase 1 required) or split (Phase 4).

This is a stronger check than the one it replaces, not a weaker one. The line form
proved "this token is on line N"; the release-gate history in
`test_compliance_claims.py` documents seven citations that passed that check while
naming the wrong thing. The symbol form proves "this file defines this name", with
`ast`, so a mention in a comment does not count. `test_compliance_claims.py` gained
`SYMBOL_CITATIONS` and `test_every_symbol_citation_names_a_real_definition`, and
`tools/_gen_citation_table.py` learned the form so a citation it cannot see cannot
be silently omitted from the table it maintains.

### Phase 1 — the two defects: done, and both grew under review

**§2.6 (CWD-relative paths). Fixed: five sites, not the four the plan listed.**
A fifth site was found while implementing: `MESH_INTAKE_DIR` defaulted to
`./data/intake`, i.e. the working directory. `sbom.json` was a sixth read, anchored
to the installation because `python tools/gen_sbom.py > sbom.json` writes it to the
repo root — it is a build artefact, not a data artefact.

One helper, `_out_dir()`, resolves `$MESH_OUT_DIR` against the first *configured*
data root when it is relative. The compliance score, the compliance-document
download and the intake directory now go through it; `_data_roots()`'s fallback is
anchored to the installation and warns once instead of silently following the CWD.
`test_artefact_paths_follow_the_data_root.py` (12 tests) pins each path with the CWD
deliberately different from the data root.

**Two deliberate deviations, both about migration rather than correctness:**

1. `$MESH_API_AUDIT_LOG` (`./.silos/api-audit.jsonl`) and `$MESH_AUTH_DB`
   (`./.silos/auth.sqlite`) are **left CWD-relative**. They are custody and
   credential state: repointing their defaults would orphan an existing
   deployment's signed audit chain and its user accounts. That is a migration with
   a cutover, not a bug fix, and it must not be smuggled into this one. Artefacts
   that can be regenerated (`out/`, `intake/`) may move; state that cannot may not.
2. `slm/train/{qlora,merge}.py` defaults are **left CWD-relative**. They are
   human-invoked CLI defaults, overridable with a flag, in the same convention
   every CLI uses; they are never read by the service. The plan graded them "low —
   CLI-overridable" and that grading was right.

**§2.7 (`semantic_worker` O(n²)). Fixed, and it was an outlier.** `candidates()`
now `yield`s, matching `EmbeddingWorker` and `IdentifierWorker`, which already did.
The docstring that justified the list described an orchestrator that no longer
exists. Blast radius was checked rather than assumed: exactly one product caller
(`orchestrator.py`, already a `for` loop) and all 14 test call sites already coerce
to `list`/`set`. `test_semantic_worker_candidates.py` (5 tests) pins the laziness
and the emission order, which is the only property the list form bought.

### Findings discovered while implementing (new, not in §2)

- **`docs/RUNBOOK.md`'s `app.py:NNN` citations are stale by hundreds of lines** —
  it cites `app.py:475-481` for `MESH_DATA_ROOT`, which lives near line 1 600.
  No test checks documentation citations: `test_compliance_citations_wide.py`
  scans `mesh_silos/compliance/*.py` only. The four rows this change touched were
  converted to `::symbol` form; the rest of the document is still stale.
- **`docs/RUNBOOK.md` documented a behaviour that no longer exists**: "[the data
  root is a]lso searched for `models/*.gguf`". Nothing in `mesh_silos/backend/`
  looks for a GGUF — that auto-detection was removed when the LLM became opt-in.
  Dropped from the table.
- **`test_backend.py::test_compliance_md_downloads` wrote its fixture to a
  hard-coded `./out/compliance`**, so it passed only while the endpoint read the
  process CWD. It now writes to `_out_dir()/compliance`, which is the contract it
  means to test.
- **`.coveragerc` was inert, and had been for the whole rename.** Every path in its
  `omit` list began `silos/`, the package name from before v0.8.62 renamed it to
  `mesh_silos`. Coverage matches those literally, so no exclusion ever applied —
  while `make coverage`'s `fail_under = 85` had been written for the configuration
  the file *intended*, which measures **84.5 %**. This was found by writing
  `docs/PRODUCT_AUDIT.md` and trying to make its central number reproducible: the
  document said 82 % and the tool said 82 %, but for a different tree than the file
  described. It also explains why the same source measured 9 523 and then 9 816
  statements across passes — the denominator had been drifting.
  Resolved conservatively: `omit` is **empty**, `fail_under` is **deleted**, and
  the training path's 483 statements sit at 0 % in the report. See §2.10.
- **The same file misplaced its report options, one level down from the defect
  above.** `show_missing`, `skip_empty` and `exclude_lines` were written under
  `[run]`, where coverage ignores them — with a `CoverageWarning` printed on
  **every run** that nobody read. So the `pragma: no cover` exclusions were never
  applied either. Two inert mechanisms in one config file, and the warning that
  named one of them was on screen the whole time.
- **The PyInstaller spec looked one directory above the repository.**
  `REPO = Path(SPECPATH).parent`, so `frontend_out` never existed, the
  `if frontend_out.exists()` guard skipped the UI **in silence**, the
  `models/*.gguf` glob matched nothing, and `datas` then failed outright on
  `LICENSE` (`Unable to find 'C:\...\Escritorio\LICENSE'`). Found by running the
  build, which had never been run. A binary from that spec would have served an
  API with no interface attached.
- **`mesh_silos/__main__.py` used relative imports, so the packaged binary could
  never start.** PyInstaller executes the entry script as `__main__` with no
  parent package: `ImportError: attempted relative import with no known parent
  package`, before a port was opened. Every test imported `mesh_silos` as a
  package — the one thing a bundler does not do. `tests/integration/
  test_entry_point_runs_as_a_script.py` now runs the file the way a bundler does.
- **`hf2gguf._map_tensor_name` contradicted both of its own comments.**
  `rotary_emb.inv_freq` was in the mapping table marked "optional, ignored" and the
  docstring said the function "returns None if the tensor should be skipped (e.g.
  rotary inv_freq — derived at inference time)". The table won, so the tensor *was*
  written into the GGUF. Resolved in the direction both comments describe, because
  skipping cannot break a file while an unexpected tensor produces load warnings.
- **`tools/_audit_deps.py` — the new gate — was itself blind on its first run.**
  `pip-audit`'s `skip_reason` is a **string**, and the loop iterated it, reporting
  74 "skipped packages" that were 74 characters of one sentence. It printed PASS
  either way. This is the same defect class as the three above, found immediately
  because the tool's own output was compared against the raw JSON rather than
  trusted. Fixed, with the parser extracted so it can be tested without network.
- **The Dockerfile's `COPY backend/ ./backend/` outlived the package it copies.**
  Added when the build first failed with "package directory 'backend' does not
  exist", it survived the v0.8.65 move of that package into `mesh_silos/backend/`
  and removal from `[tool.setuptools] packages` — so from v0.8.65 every container
  build failed at that instruction. `tools/_verify_dockerfile.py` now checks every
  COPY source, every stage reference, the install ordering rule and the CMD, and
  has explicit negative tests for each.

### Phase 0 — make the work measurable: done

Without this, every later phase would be "I optimised it, trust me". Two budgets
and one gate:

- **SQL statements per column** — `tools/_measure_weave_budget.py --statements N`.
  Counted with `sqlite3.Connection.set_trace_callback`, attached by wrapping
  `sqlite3.connect`, rather than by patching `execute`. Two measured reasons for
  that choice: the callback fires for every statement SQLite actually *runs*, so a
  query routed through the connector's read-only cursor is counted like any other,
  and `sqlite3.Cursor.execute` is an immutable C slot that **cannot be patched at
  all** (`TypeError: cannot set 'execute' attribute of immutable type`).
  Reproduces the defect exactly: **13 602 statements / 3 200 columns = 4.25 per
  column**, identical to the Phase-D figure. Ceiling `6.0/column` as a regression
  guard; it comes down to ~1.6 in Phase 2.
  *Stated limit:* this counts the plain `sqlite:` connector only. A
  `sqlalchemy+sqlite:///` silo reads **zero** here, because SQLAlchemy's dialect
  holds its own reference to the DBAPI `connect` and bypasses the wrapper —
  measured, not assumed. `sqlite:` is also the connector §2.1 is about.
- **API response bytes per route** — `tools/_measure_api_budget.py --tables N`.
  Registers the warehouse through the real `POST /api/silos` and weaves it through
  the real job queue, then compares each route's **warm body** in bytes against a
  per-route ceiling. Measured at 600 tables: `/api/silos` 211.6 KB and
  `/api/overview` 212.8 KB, which cross-checks §2.4's 1 045 KB at 3 000 tables
  (5× tables, 5.0× bytes — the linear scaling *is* the defect).
- **Coverage, gated.** `tools/ci.py` gained `budget` and `coverage` steps, both in
  its `all`; `make verify` now runs `test air-gap demo budget coverage` plus
  `_audit_stubs.py`. The old `make coverage` could never pass — its `pip install`
  line also fails on an uv-managed venv, which has **no pip** — so it was fixed to
  be uv-aware and gated on the documented floor of 81.

Both new tools are wired into `make verify` and `tools/ci.py`, so they are not
optional for the next person; and both are written as *counts and bytes*, not
durations, so they do not fail on a slower machine.

### Phase 2 — the measured hot path: done, except one item that measurement retired

**§2.1 (4.25 SQL statements per column). Fixed, and the biggest single win in the
plan.** `SQLiteConnector` gained a per-`(silo, asset)` `_TableSchema` holding the
columns and the computed natural-order clause, read once per connection. Safe
because the connector is read-only in four layers (`mode=ro`, `PRAGMA
query_only=1`, a default-deny authorizer, a class-level statement guard) —
nothing it does can change a schema underneath the entry.

| | before | after |
| --- | --- | --- |
| statements per column, weave only | 4.25 | **1.13** (−73 %) |
| statements per column, total | 4.50 | **1.50** |
| wall, 300 tables/silo | 0.902 s | **0.622 s** |

Pinned two ways: the aggregate by `--statements` (ceiling tightened 6.0 → 1.8),
and the *mechanism* by `tests/unit/test_sqlite_schema_cache.py`, which counts
`PRAGMA table_info` and `sqlite_master` reads through the trace callback and
asserts one of each per table — plus that `values()` and `iter_rows()` still
agree on row order, which is the property `_natural_order` exists for.

**§2.3 (hard-coded pools). Done, with one honest footnote.**
`OrchestratorConfig` gained `threads` and `candidate_batch`; the `4` and the
`_CANDIDATE_BATCH` constant are gone. `OrchestratorConfig` is now exported from
`mesh_silos.matching`, since it is how a caller configures `weave`.

*Footnote — a deviation from the plan's wording:* the plan said "one shared
pool". It is **one sizing rule** (`min(4, cpus)`, `$MESH_THREADS`-overridable)
used by two pools, not one executor shared across both phases. The phases are
sequential (profiling, then scoring), so sharing an executor between an
`as_completed` fan-out and a bounded-batch loop would keep threads alive through
the non-parallel bloom and guard work for no throughput. Same parallelism, one
fewer thing to reason about. Recorded rather than glossed.

**§2.2 (read-concurrency) — NOT DONE, and that is the finding.** The plan
hypothesised "up to 4×" from removing the connector lock. Measured instead:

| threads | warehouse, 300 tables/silo | wide files, 4 × 50 k rows |
| --- | --- | --- |
| 1 | **0.665 s** | 5.827 s |
| 2 | 0.714 s | **5.369 s** |
| 4 | 0.704 s | 5.398 s |
| 8 | 0.835 s | 5.748 s |
| 16 | 0.935 s | — |

The weave is fastest *single-threaded* on the warehouse axis and never better
than +9 % on the wide-file axis. So the lock is not the constraint — the GIL is,
and extra threads add handoff and contention. The cap is consequently 4 (where 8
is worse on both axes), derived from the host rather than fixed at 4 for every
host including a two-core laptop.

Declining this is the valuable half: it is a refactor of a module that enforces
read-only in four layers, and the measurement says the gain is not there. It is
closed as measured-and-declined, with the reopening condition stated
(`docs/PERFORMANCE.md`): a profile showing time inside `SQLiteConnector._lock`
rather than inside `signature_from_values`. `tools/_measure_threads.py` is the
tool that would show it.

### Phase 3 — API scale: done, and the first design was wrong

**§2.5 (per-request chain verification). Fixed.** `_verify_api_signed_log` is
cached on the chain file's identity — path, size, mtime_ns and anchor — so an
append, a same-size rewrite or an anchor change all invalidate it. Both
directions are asserted, because a cache that outlives a tamper is a security
defect rather than a bug: `tests/integration/test_compliance_verify_cache.py`
counts `verify()` calls through a delegating wrapper and checks that an unchanged
chain verifies once and a changed one verifies again.

One finding came out of writing that test rather than out of reading the code:
with a *mismatched* anchor, `verify()` returns the length of the prefix it
managed to check, not the chain length. So a wrong anchor reports a **small**
entry count beside `verified=False`, never the full count. That is the honest
behaviour and it is now asserted, because the alternative — a wrong anchor
reporting the whole chain as verified — would be the exact over-read v0.8.38
removed from the boolean.

**§2.4 (the catalogue). Fixed, and the first design was retired by a
measurement.**

| route | before | after |
| --- | --- | --- |
| `/api/silos` | 211.6 KB | **0.4 KB** |
| `/api/overview` | 212.8 KB | **1.6 KB** |
| `/api/silos/{name}/assets?limit=50` | — | 17.7 KB |

The first design was to page `/api/silos` **by silo** — `limit`/`offset` over the
list of registered silos. The measurement retired it immediately: the size
problem was never the number of silos, it was *one* silo holding 300 tables and
2 400 columns, so paging by silo would have left the response byte-for-byte as
large. What actually fixes it is not inlining the catalogue at all:

- `/api/silos` and `/api/overview` return a **summary** (`name`, `uri`, and
  `assets` / `columns` / `rows` counts) — constant-size, so their byte ceilings
  are absolute rather than a pre-fix regression guard;
- the catalogue moved to `GET /api/silos/{name}/assets`, paged and filterable
  server-side, where a **page** is bounded by `limit` rather than by the table
  count;
- the envelope (`items`/`total`/`count`/`offset`/`limit`) is the one `/api/pairs`
  already returned, so there is one pager shape in the API rather than three.

Adding a route means the authorisation matrix, so `GET /silos/{name}/assets` is
in `auth.ROLE_MATRIX`, in the rendered docstring (regenerated with
`render_role_matrix_doc()`, not hand-written) and in
`tests/integration/_role_probes.py`. `test_role_matrix.py` and
`test_token_revocation.py` both walk it now, which is what "a new route inherits
the boundary" is supposed to mean.

The frontend followed: `SiloSummary` is counts, `getSiloAssets(name, {...})` is
the catalogue, the Silos page fetches its cards' assets per silo (bounded at
`ASSETS_PER_CARD`) and its catalogue one page at a time with a debounced
server-side filter. The card no longer renders a slice of a shared in-memory
catalogue, which was the client half of the same defect.

The shape change to `/api/silos` is deliberately breaking rather than a second
parallel route: a client that read the old body as a bare list finds out
immediately instead of silently showing an empty warehouse. Two tests read it as
a list and were updated; the compiler-less JSON consumers are the frontend,
which is in this commit.

**Phase 3 item 10 (extend the budget until every route is inside it). Done** —
`tools/_measure_api_budget.py` now measures ten routes including the paged
catalogue, and the ceilings are sets of absolute byte counts rather than
"pre-paging" guards.

### Phase 4 — structure: item 11 done, two modules extracted, **route split deferred**

**Item 11 (the line-form citation). Done in an earlier commit** — `app.py:2829`
is `app.py::save_intake` now, verified against the file's definitions rather
than against a line number. That was the prerequisite: it is what makes editing
`app.py` safe, and it is what made the rest of this work possible.

**Two modules extracted, which is 187 lines out of the file:**

| module | lines | what |
| --- | --- | --- |
| `backend/artefacts.py` | 120 | data roots, `$MESH_OUT_DIR`, the installation root |
| `backend/paging.py` | 67 | the paged envelope, the page cap, the silo summary |

`app.py`: **3 296 → 2 925 lines**. Both modules depend on nothing in `app.py`,
which is why they are the two that can move without a circular import: the
paging helpers are pure, and the path helpers are what the CLI, the API and the
tools have to agree about — an agreement that was living inside the largest file
in the tree.

**The `routes/*.py` split in §2.8 is deferred, and it is deferred on purpose.**
The other four modules in that proposal all need `_state`, `_queue`,
`_user_store`, `record_audit` and `_compliance_payload`, which today live in
`app.py` — so moving the routes requires a new `deps.py` holding every singleton
first, or the routes import `app.py` while `app.py` imports the routes. That is
a multi-file refactor of route registration, the four-layer read-only enforcement
tree and the authorisation matrix at once, and it is a *maintainability* change
rather than a product one: nothing a user or an evaluator sees changes.

Deferring it is the same call as §2.2, with a different reason. §2.2 was declined
because the measurement said the gain was not there. This one is deferred because
the remaining verification budget would not cover it to the standard the rest of
this plan holds itself to — and a half-split `app.py` is worse than an unsplit
one, because the invariants that make the split safe (no import cycles, the
matrix in one place, `_state` written once) are exactly the ones a partial move
breaks. The next step is written down so it is a plan and not a shrug: extract
`deps.py` holding the singletons and the identity helpers, extract the
`compliance_view.py` module from §2.8, then move the routes — one router at a
time, re-running `test_role_matrix.py` and `test_token_revocation.py` between
steps so a broken boundary cannot travel.

### Phase 5 — product: done except the feature that needs a decision

**Item 13 (server-driven catalogue paging). Done in Phase 3** — the Silos page
fetches its catalogue from `/api/silos/{name}/assets` one page at a time, with a
debounced server-side filter, and its cards fetch their own bounded page per
silo. `catalogueRows` built over an in-memory copy of the whole warehouse no
longer exists.

**Item 14 (a scale fixture for the UI). Done, as a measurement rather than a
harness.** A browser fixture driven at 3 000 tables would measure the *DOM*, and
the DOM was never the problem: `CATALOGUE_PAGE` has bounded the rendered rows
since U-02 and that bound is a constant. What was unbounded was the **payload**,
and that is now measured at both ends — the API budget against a 600-table
warehouse, and `tools/_measure_ui_budget.py` against the real export. The honest
summary: the client no longer receives a catalogue it does not render, and the
render window is unchanged and constant.

**Item 15 (per-route JS budget). Done — and it retired its own premise.** The
graph engine was already route-split by Next, and the real finding is that every
route pulls 262–303 KB gzipped of JavaScript. That is now measured, published and
gated, with a confinement check that fails the build if cytoscape ever reaches
the shared layout.

**Item 16 (publish the numbers). Done.** `docs/PERFORMANCE.md` carries all five
budgets — rows, tables, SQL statements, API bytes, UI bytes — with the
measurements each is set from, plus the coverage figure and its distribution.
Every claim this plan makes has one home.

**Item 17 (transition/conversion tables and a review workflow). NOT DONE, and
still blocked on a decision.** It needs an answer on semantics before it is
scheduled, exactly as §2.9 recorded. Nothing in this plan was allowed to invent
that answer — a spec guessed here would be a feature nobody asked for with a
rationale nobody can check.
