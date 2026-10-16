# Performance budget

This file exists because §7 of [`VERIFICATION_PLAN.md`](VERIFICATION_PLAN.md)
asked for the weave budget to be *formalised*, and a budget written after
seeing the number is not a budget. The numbers below were measured first,
the ceilings were then set with headroom, and the ceilings live as
constants in a tool that **exits non-zero** when they are exceeded
(`tools/_measure_weave_budget.py`). A number in a document is a wish; a
number a tool fails on is a gate.

## The method

```
python tools/_measure_weave_budget.py --rows 10000     # default
python tools/_measure_weave_budget.py --rows 100000    # scaling check
```

The tool builds the synthetic fixture (`mesh_silos.fixtures.massive`,
deterministic, seed `20260516`), weaves four silos, and reports wall time
and peak memory. Time and memory are measured in **two separate passes**
on purpose: `tracemalloc` tracks every allocation and slows execution by
2–3×, so a wall time measured under it would measure the profiler.

The scale is rows per silo; the budget is expressed **per 1,000 rows** so
it survives a change of scale.

There is a **second axis**, and it is the one a warehouse lives on:

```
python tools/_measure_weave_budget.py --tables 600     # tables per SQLite silo
```

A real warehouse has a few thousand *tables*, and almost every cost in the
pipeline is a function of **columns across tables**, not of rows within one.
It is a separate axis rather than a bigger number on the first because the
two costs have different shapes: rows are streamed, columns are enumerated.
The budget is expressed per 1,000 tables (registration) and per 1,000
columns (the weave).

## Measured, rows axis (2026-10-15)

Machine: Intel Core Ultra 7 255H (16 cores), 64 GB DDR5-5600, Windows 11.
Four silos (3 CSV + 1 XLSX), LLM disabled, seed `20260516`.

| rows/silo | total rows | wall (s) | peak heap (MB) | ms / 1k rows | KB / 1k rows | pairs |
| --- | --- | --- | --- | --- | --- | --- |
| 10,000 | 40,000 | 4.38 | 10.9 | 109.4 | 279 | 307 |
| 100,000 | 400,000 | 4.54 | 17.9 | 11.3 | 46 | 307 |

Two things to read from the table, and both are the point:

* **The per-row cost falls with scale.** The XLSX parse is a fixed ~4 s,
  so at 10,000 rows it dominates the average and at 100,000 it disappears
  into it. The small-scale row is therefore the *conservative* one, and
  the budget is calibrated against it.
* **The pair count is constant** (307 → 307 for 10× the rows), and it is
  unchanged from the previous measurement's 397 only in the sense that it
  *moved*: 2026-10-11 read 397, and U-01 (the schema in the column
  identity) and U-03 (grouping identifier candidates by CType) changed which
  pairs the fixture produces. 307 is the current figure on both sides of the
  candidate-generation work, i.e. that work was output-neutral here.

## Measured, tables axis (2026-10-15)

Two SQLite silos, `mesh_silos.fixtures.warehouse`, LLM disabled, seed
`20261015`. Most tables are unlinked noise; a small minority share an
identifier so a run has something real to find.

| tables/silo | tables | columns | register (s) | weave (s) | peak heap (MB) | pairs |
| --- | --- | --- | --- | --- | --- | --- |
| 300 | 600 | 4,800 | 0.28 | 1.67 | 19.2 | 6 |
| 600 | 1,200 | 9,600 | 0.47 | 2.50 | 32.6 | 15 |

| Budget | per 1k tables | per 1k columns |
| --- | --- | --- |
| measured, 600 tables | 393 ms | 348 ms |
| measured, 1,200 tables | 393 ms | 261 ms |

* **Registration is linear and cheap** — 473 → 393 ms per 1,000 tables, i.e.
  flat — because the row counts are deferred above a table threshold
  (U-04). Before that each table cost a `SELECT COUNT(*)`, a full scan:
  the same fixture could not be registered in a usable time at all.
* **The weave is linear in columns** — 348 → 261 ms per 1,000 columns. It
  was not: `DistributionWorker.candidates` walked every column pair in the
  silo applying two **per-column** predicates, so on this fixture it spent
  16.6 s of a 21.6 s weave and made **46 million** `CType` enum lookups on
  columns it had already decided to skip. The per-1k-column cost *rose* with
  scale (1036 → 1411 ms) until the guard was hoisted out of the loop; it is
  flat now.

Both figures are checked by `--tables`, which gates on the ceilings below.

## The written budget

| Ceiling | Value | Headroom over the worst measured |
| --- | --- | --- |
| time | **400 ms / 1,000 rows** | 3.7× (worst measured 109.4) |
| memory | **4,000 KB / 1,000 rows** | 14.3× (worst measured 279) |
| registration | **1,500 ms / 1,000 tables** | 3.2× (worst measured 473) |
| weave | **1,500 ms / 1,000 columns** | 4.3× (worst measured 348) |
| **SQL statements** | **1.8 / column** | 1.2× (worst measured 1.50) |
| **API response bytes** | per route, see below | 1.4× on the catalogue page |

The last two were added on 2026-10-16, in Phase 0 of
`docs/IMPROVEMENT_PLAN.md`, and they belong in this file rather than only in
their tools because they are the two the *other* four cannot see. A redundant
`PRAGMA table_info` inside a per-column loop is cheap per call and invisible in
a function-level profile; a 1 MB JSON body is not slow to produce, it is slow to
*parse on the client* and it is what `GZipMiddleware` does not fix.

Run them:

```
python tools/_measure_weave_budget.py --statements 300    # SQL statements / column
python tools/_measure_api_budget.py --tables 300          # bytes / route
```

Both are also steps of `python tools/ci.py budget` and are run by
`make verify`/`make budget`.

These are regression ceilings, not a promise for a given laptop. They are
set to catch a *pathology* — a lost blocking step, an accidental all-pairs,
a structure that stops being pruned — not to grade a machine. A run that
trips them is a signal to look, not automatically a broken build.

### Measured, SQL-statement axis (2026-10-16)

Two SQLite silos, `mesh_silos.fixtures.warehouse`, opened with the plain
`sqlite:` scheme so the trace callback is on the connector's own path, LLM
disabled, seed 20261015. Counted with `sqlite3.Connection.set_trace_callback`
(attached by wrapping `sqlite3.connect`), not by patching `execute`: the
callback fires for every statement SQLite actually runs, and
`sqlite3.Cursor.execute` is an immutable C slot that cannot be patched at all.

| tables/silo | tables | columns | statements | per column | wall |
| --- | --- | --- | --- | --- | --- |
| 200 | 400 | 3,200 | 14,406 (804 registration + 13,602 weaving) | **4.50** | 0.90 s |
| 300 | 600 | 4,800 | 7,206 (1,804 registration + 5,402 weaving) | **1.50** | 0.62 s |

**Before the fix: 4.25 statements per column in the weave alone, where the data
needs 1.** After: **1.13**. The 73 % cut is one change — a per-`(silo, asset)`
`_TableSchema` on `SQLiteConnector` — removing a `PRAGMA table_info` that
`values()` ran per *column* for a per-*table* fact, and a `_natural_order()` that
re-read `sqlite_master` **and** `PRAGMA table_info` on every call. Wall time on
the same fixture: 0.90 s → 0.62 s.

The remaining 1.13 is the floor for this design: one `SELECT` per column, plus a
one-off `PRAGMA`/`sqlite_master` pair per table. The ceiling above is set just
above it, so a per-column query returning fails the build.

### Measured, thread scaling (2026-10-16) — and a non-decision

`tools/_measure_threads.py`, two axes because they are bounded by different
things: the warehouse axis is almost all `signature_from_values` (pure Python,
holds the GIL) and the wide-file axis is more parsing (releases the GIL).

| threads | warehouse, 300 tables/silo | wide files, 4 × 50 000 rows |
| --- | --- | --- |
| 1 | **0.665 s** | 5.827 s |
| 2 | 0.714 s | **5.369 s** |
| 4 | 0.704 s | 5.398 s |
| 8 | 0.835 s | 5.748 s |
| 16 | 0.935 s | — |

**More threads is never better, and eight is worse than four on both axes.**

The orchestrator's pools were the literal `4` on every host. That value
survives — but derived from the CPUs actually available (`min(4, cpus)`, so a
two-core laptop gets two), overridable with `$MESH_THREADS` or
`OrchestratorConfig(threads=...)`, and now backed by the curve above instead of
by habit.

**This retires a hypothesis, and the retirement is the point.** Phase 2 item 7
of `docs/IMPROVEMENT_PLAN.md` (§2.2) proposed making connector reads concurrent,
on the reasoning that the profiling threads serialise behind
`SQLiteConnector._lock` and that removing the lock would give "up to 4×". The
curve says otherwise: the weave is *fastest single-threaded* on the warehouse
axis, so the lock is not what bounds it — the GIL is, and more threads only add
lock handoff and context switching. Rewriting a concurrent read path through a
module that enforces read-only in four layers, to buy nothing measurable, is the
trade this file exists to refuse. The item is closed as measured-and-declined,
not quietly dropped.

What *would* reopen it: a workload whose profile shows time inside
`SQLiteConnector._lock` rather than inside `signature_from_values`.

### Measured, API response-size axis (2026-10-16)

Two silos, `--tables 300` (600 tables, 4 800 columns), registered through the
real `POST /api/silos` and woven through the real job queue, warm bodies:

| route | before | after | ceiling |
| --- | --- | --- | --- |
| `/api/silos` | **211.6 KB** | **0.4 KB** | 8 KB |
| `/api/overview` | **212.8 KB** | **1.6 KB** | 16 KB |
| `/api/silos/{name}/assets?limit=50` | — | 17.7 KB | 64 KB |
| `/api/pairs?limit=50` | 6.7 KB | 6.7 KB | 64 KB |
| `/api/audit` | 1.3 KB | 1.3 KB | 64 KB |
| `/api/graph` | 0.7 KB | 0.7 KB | 64 KB |
| `/api/compliance` | 0.5 KB | 0.5 KB | 16 KB |
| `/api/jobs` | 0.3 KB | 0.3 KB | 16 KB |
| `/api/artifacts` | 0.1 KB | 0.1 KB | 16 KB |
| `/api/auth/users` | 0.1 KB | 0.1 KB | 16 KB |

The 211.6 KB cross-checks the plan's §2.4 figure of 1 045 KB at 3 000 tables
exactly (3000 / 600 = 5×; 211.6 × 5 = 1 058), so the payload was **linear in the
catalogue**. It is now a *summary* — name, URI, and three counts — and the
catalogue has its own paged route. So `/api/silos` and `/api/overview` no longer
scale with the warehouse at all, and their ceilings are absolute rather than a
pre-fix regression guard.

`/api/silos/{name}/assets` *does* scale with the catalogue, because that is what
a catalogue is — but a **page** of it does not. 17.7 KB for 50 assets is bounded
by `limit`, not by the table count, which is what makes the byte budget a real
invariant rather than a scale-dependent guess.

Paging is over **assets, not silos**: the size problem was never the number of
silos, it was one silo holding thousands of tables, so paging over silos would
have left the response exactly as large. That was the first design and the
measurement retired it.

Two things this leaves in place, stated rather than discovered later: the
`/api/compliance` cost is per-*request* Ed25519 verification, now cached on the
chain file's identity (132.6 ms → sub-millisecond on repeat calls); and the
147 ms `/api/overview` at 3 000 tables was serialisation of the megabyte, so it
should be read as a consequence of the payload and not as interpreter overhead.

## Related numbers

* `tools/bench_reasoner.py` and `tools/bench_slm.py` cover the LLM side;
  the tie-breaker's cost is dominated by the local model, not by MESH_SILOS.
* `tools/_profile_weave.py` is the cProfile breakdown of the same weave,
  for when a ceiling is tripped and the question becomes *which stage*.
* `tools/_measure_threads.py` is the pool-size sweep, and the tool that would
  reopen the concurrency question if the profile ever moved inside the
  connector's lock.

### Measured, frontend weight (2026-10-16)

`tools/_measure_ui_budget.py`: the initial JavaScript each exported route loads,
summed over the unique chunks its HTML references, **gzipped** because that is
what crosses the wire. All 14 routes, worst first:

| route | raw | gzipped | ceiling |
| --- | --- | --- | --- |
| `/map` | 1 458.2 KB | **454.4 KB** | 500 KB |
| `/results` | 958.4 KB | **303.4 KB** | 320 KB |
| `/compliance` | 886.8 KB | 279.5 KB | 320 KB |
| `/intake` | 881.5 KB | 278.4 KB | 320 KB |
| `/` | 874.2 KB | 275.1 KB | 320 KB |
| `/model` | 872.9 KB | 274.6 KB | 320 KB |
| `/review` | 870.2 KB | 273.8 KB | 320 KB |
| `/silos` | 871.3 KB | 273.2 KB | 320 KB |
| `/observability` | 861.3 KB | 270.6 KB | 320 KB |
| `/audit` | 859.6 KB | 270.1 KB | 320 KB |
| `/artifacts` | 855.5 KB | 269.2 KB | 320 KB |
| `/login` | 844.8 KB | 265.8 KB | 320 KB |
| `/404`, `/_not-found` | 835.9 KB | 262.5 KB | 320 KB |

Two things this establishes, and one of them corrects the plan.

**The graph engine is already route-split.** §2.9 item 3 assumed the 520 KB
cytoscape chunk was "the largest single cost" and should be split so it is
fetched only when the graph is shown. Measured: that chunk is referenced by
exactly one HTML file, `out/map/index.html`. Next's per-route code splitting had
already done what the item asked for, and the honest response is to correct the
plan rather than "fix" a non-problem. The confinement is asserted by the tool
now, so a future import that pulls cytoscape into the shared layout fails the
build instead of quietly adding 180 KB to every screen.

**And the number nobody had is 262–303 KB before the graph route.** The plan had
been quoting the size of *one chunk* as if it were the page's cost; the actual
per-route weight is the sum of every chunk the route preloads, which is roughly
twice that. It is not a defect — it is minified React 19 plus the app's own
components — but it is the number a per-route budget has to be built on, and it
is now measured and gated rather than assumed.

### Coverage (2026-10-16)

`coverage run --source=mesh_silos -m pytest tests -q`:

```
TOTAL   9816 statements   1722 missed   82%
```

Enforced by `COVERAGE_MIN = 81` in both the `Makefile` and `tools/ci.py`, and it
is a **one-way ratchet**: it moves up as coverage rises and never down. It is 81
rather than 85 because 85 is unreachable here — `mesh_silos/slm/train/` holds
**483 statements at 0 %** (`qlora` 72, `merge` 128, `hf2gguf` 113, `cli` 57) and
imports `torch`/`transformers`/`peft` at call time, none of which is an installed
extra. No test imports any of the four; `tests/unit/test_slm_train.py` imports
only `slm/train/dataset.py`, which is why that one file reads 100 %.

Those 483 statements are **counted, not excluded**, and that is deliberate.
`.coveragerc` used to list three of the four in `omit`, but every path in that
list was prefixed `silos/` — the package name from before the v0.8.62 rename to
`mesh_silos` — so the list had never applied to anything. Repairing the prefix
would have read 84.5 %. It was not repaired: all four modules **import cleanly in
this environment** (measured, by importing them), so they are *untested* rather
than *untestable*, and omitting testable code raises the headline figure without
adding an assertion. `omit` is empty, the duplicate `fail_under = 85` is gone,
and the gap between 82 and 85 is now attributable to a named, visible 483-line
hole that only tests can close.

The distribution matters more than the total, so it is stated beside it. The
largest miss in *reachable* code is `slm/reasoner.py` — 317 statements at 81 % —
which is the LLM core the semantic worker depends on.

## The semantic reasoner: what it is, and what it is not

Measured on the maintainer laptop (Intel Core Ultra 7 255H, 64 GB, no GPU
used), 2026-10-14:

| Fact | Value |
| --- | --- |
| Model | EuroLLM-1.7B-Instruct Q4_K_M, GGUF, 996 MB |
| Backend | `llama-cpp-python`, **in-process**, pure CPU, 6 threads |
| Load time | ~1.4 s, once per process |
| Per-call latency | 6–9 s (one column pair) |
| Prompt size | ~1–2 k tokens (2 columns + 5 samples each) |
| Model `n_ctx_train` | **8192** |
| Runtime `n_ctx` | `MESH_LLM_CTX` (default **2048**) |
| YaRN / rope scaling | **none** — and none is needed |

The reasoner is a **tie-breaker**, not a data reader. It is shown two
columns and five sampled values each; it never receives a table, a result
set or a database, and its prompt is far below even the 2048 default.
There is therefore no 1 M-token context, no YaRN, and no attempt to fit
"all internal table contexts" into a model window — nor should there be:
a long context is the *wrong* instrument and would not fit a 6 GB laptop.

Scale comes from the **profile**, not the prompt. Every column is reduced
to a fixed-size signature by **reservoir sampling** (never more than the
sample size in memory — see `mesh_silos/profilers/reservoir.py`), so a
silo of ten rows and a silo of a billion rows cost the same per column:
the pipeline streams and samples, it does not materialise. That is why
"parse millions/billions without crashing" is a property of the profiler
and the blocking, not of the LLM. See the ceilings above.

The reasoner is **off by default** (`--with-llm` / `MESH_LLM_ENABLED=1`;
`MESH_LLM_DISABLED=1` is the kill-switch). With it off — the default —
the run is fully deterministic and depends on no model at all.

---

## A measured non-decision: the backend is not going to be rewritten

**Asked 2026-10-15:** should the backend move to Rust (or similar) "so it is
much faster"? This section exists so the question does not have to be
re-litigated from memory, and so the answer can be checked rather than
believed.

**Measured on this machine, on the synthetic bank (6 silos, 35 columns,
308 rows, 335 candidate pairs):**

| What | Measured | Budget or point of reference |
| --- | --- | --- |
| `/api/pairs` — the heaviest read, 335 pairs / 257 KB of JSON | **4 ms** to parse, **2 ms** to serialise | — |
| `weave` end to end | **133.8 ms / 1,000 rows** | 400 ms / 1,000 rows ceiling, 3.0x headroom |
| `weave` peak heap | **312 KB / 1,000 rows** | 4,000 KB ceiling, 12.8x headroom |

An API that answers in **6 ms** and a pipeline that runs **three times under
its written ceiling** are not bound by the interpreter. A Rust rewrite would
be attacking the 6 ms, and it would cost the property that makes this thing
deployable at all: today it installs as **one Python wheel, with no compiler
and no per-platform binary**, which is what `tools/_verify_wheel_install.py`
proves end to end. It would also add a second implementation of every
security control the DPIA cites — the air-gap guard, the identifier quoting,
the signed chain — and two copies of a security control that can silently
disagree is the exact failure this codebase keeps finding and fixing.

**If it ever does become slow, the order is:** measure which stage, then fix
that stage. `python tools/_measure_weave_budget.py --rows 100000` already
reports per-stage time and memory in two separate passes, so the answer to
"which stage" is one command away. Replacing the language is the last step,
not the first, and it is only justified by a number this file would have to
record first.

**What would change this decision:** a workload where the API responds in
hundreds of milliseconds, or the weave exceeds its ceiling on realistic data
with the blocking already tightened. Neither has been observed.
