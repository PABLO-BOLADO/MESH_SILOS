# MESH_SILOS — Audit (Sprint 1 → 0.1 readiness)

> **This is a frozen snapshot of Sprint 1, taken when the project was
> v0.1. It is kept as the record of what the first audit found and
> what it cost to fix — not as a description of the current
> project, which is at v0.8.37.**
>
> Every number below is the v0.1 number: ~5,700 lines, 90 tests, 29
> MATCH pairs, 4 artefacts, one matcher. They were true when
> written and are not true now. The line that used to say "where
> MESH_SILOS stands today" is the reason this banner exists.
>
> Several findings were closed long ago, and later audits found real
> defects this one missed — including a forged audit chain that
> passed its own verification. For the current state read the
> README, `SECURITY.md` and `CHANGELOG.md`; for the current
> compliance register see `mesh_silos/compliance/generators.py`.

> Honest, evidence-driven assessment of where MESH_SILOS stood at the end
> of Sprint 1 versus what it claimed to be, plus a prioritised
> improvement roadmap. Filed in `docs/AUDIT.md` so the audit is
> itself version-controlled.

**TL;DR.** Sprint 1 ships a working bootstrap that meets the §16
acceptance on a 60-customer synthetic bank fixture. The codebase is
small (~5,700 lines including docs), the demo produces 29 MATCH
pairs and the chain-of-custody is verified. But the project is
**honestly alpha** — fit for early evaluation and design review, not
yet fit for a real bank / insurer pilot. The blockers below are the
gap.

## How the audit was done

1. Re-read §2 (non-negotiables), §13 (anti-AI-slop), §16 (Sprint 1
   acceptance) and §14 (sprint plan).
2. Inspected every module in `mesh_silos/` and the workflow scripts.
3. Ran `python scripts/run_tests.py` and `mesh_silos verify` end-to-end.
4. Cross-referenced the README / docs against what the code does.

## What's actually working (green)

| Capability | Evidence |
| --- | --- |
| `make verify` is the canonical release check | `scripts/run_tests.py` 90 tests OK; `mesh_silos verify` writes 4 artefacts + `artefacts.sha256`. |
| Match-by-content is enforced | `IdentifierWorker` only promotes pairs whose content-derived `CType` matches; header alone never promotes. |
| Payroll hard-exclusion works | `EXCLUDED_PATTERNS` + `promotion()` short-circuit `EXCLUDED` before `MATCH`. |
| GDPR Art. 9 reduction | `SPECIAL_PATTERNS` + `pii_for()` + `promotion() → REDUCED`. |
| Read-only on user data | SQLite `mode=ro`; connector protocol has no write methods (test `TestReadOnlyContract` enforces it). |
| No outbound network | CLI monkey-patches `socket.create_connection`; `mesh_silos check-air-gap` proves it. |
| Synthetic bank fixture | 6 silos, deterministic, 60 fictional customers. |
| CLI surface | All §16 commands implemented (`init / silo add / inspect / weave / export / map / demos / fixtures / check-air-gap / verify`). |

## Issues, by priority

### P0 — correctness / security (fix before claiming 0.1)

| ID | Where | Issue | Fix |
| --- | --- | --- | --- |
| B-01 | `mesh_silos/cli.py:cmd_init` (lines 131-134) | `init` overwrites any pre-existing `README.md` in the cwd with a 3-line stub. The integration test runs `init` in the repo root and silently destroys our rich README on every CI run. | Only write `README.md` if it does not exist; print a hint if it does. Update `test_init_creates_project` to use a `Temporary``. (`. |
| B-02 | `mesh_silos/connectors/sqlite_connector.py:_count` | `_count` runs `COUNT(*)` on every table on every `assets()` call — for a 100M-row table this is a slow blocking call before any user opt-in. | Lazy-load row counts only on first profiling pass; cache. Add a `--skip-row-count` flag for very large tables. |
| B-03 | `mesh_silos/connectors/registry.py` | `_REGISTRY` is a plain dict with no thread-safety; `register()` twice silently overwrites. | Add a `threading.Lock` and a `WARN_ON_REPLACE` toggle (default warn-on-replace). |
| B-04 | `mesh_silos/connectors/sqlite_connector.py` | With `check_same_thread=False`, two threads calling `values()` simultaneously can produce interleaved results because the same `sqlite3.Connection` cursor is shared. Sprint 1 only reads; this is *currently* safe but a foot-gun for the future. | Document the contract loudly; switch to per-call `Connection` (open/close on every method) for Sprint 2. |
| B-05 | `mesh_silos/cli.py:cmd_verify` line ~290 | `weave()` is called without `--allow-payroll`. If a user runs `verify` against a payroll-bearing silo, `EXCLUSION` evidence is emitted (correct) — but the four artefacts still go to `out/`. There is no separate `--strict-no-payroll` mode. | Add `--strict` to `verify` that fails the pipeline if any payroll column is detected. |
| B-06 | `mesh_silos/matching/orchestrator.py` line 86 | `ThreadPoolExecutor(max_workers=min(8, len(metas)))` oversubscribes for small fixtures; on a 200-column ingest, 8 worker threads each spawn a SQLite cursor → SQLite contention / slowdown. | Cap at `min(4, cpu_count(), len(metas))`; make `max_workers` an `OrchestratorConfig` knob. |
| B-07 | `mesh_silos/profilers/schema.py:_looks_numeric` | `_looks_numeric` strips `,`, `.`, `-`, `+` then asks if the rest is digits. "1.2.3" passes (digits-only after strip). False-positive on dotted identifiers like IPs / version strings. | Tighten: require at most one decimal separator and allow at most one sign at position 0. |
| B-08 | `mesh_silos/matching/workers/identifier_worker.py` | The cross-country `NIF_ES ↔ NIF_PT` heuristic is correct for ES/PT but if a future user adds a `NIF_FR` it would silently NOT match (`NIF_FR` regex doesn't exist). | Document the limitation; add a `country_hints` config to `OrchestratorConfig` so users can opt in to per-country pairs. |

### P1 — robustness / scalability (fix in Sprint 2)

| ID | Where | Issue | Fix |
| --- | --- | --- | --- |
| R-01 | `mesh_silos/matching/orchestrator.py` | Orchestrator materialises *every* column (up to 5000 rows) into memory before profiling. With 50 columns × 5000 rows × N silos, you can OOM. | Stream values; profile on a reservoir sample. Add `max_rows_per_column` to `OrchestratorConfig` (default 10_000). |
| R-02 | `mesh_silos/connectors/parquet_connector.py` | `pq.read_table(self._path)` materialises the *entire* Parquet file at connector construction time. A 10 GB file will not load. | Switch to `pq.ParquetFile` + row-group iteration. |
| R-03 | `mesh_silos/cli.py:cmd_weave` | The `weave.json` is rewritten wholesale on every run. There is no incremental mode. For long-running data catalogues this is wasted work. | Persist signatures to `out/cache.sqlite` keyed by `(silo, asset, column, file_mtime, file_sha256)`. Skip profiles whose inputs have not changed. |
| R-04 | `mesh_silos/matching/orchestrator.py:weave` | If any connector raises during `assets()` the whole run aborts with no per-silo isolation. | Wrap each connector in a try/except; record the failure as a synthetic asset so the audit log captures it. |
| R-05 | `mesh_silos/outputs/csv_export.py` | CSV writer does not escape `,` or `"` in header names. `id_crosswalk.csv` works because identifiers are tame, but if a column is named `last, first` (real-world data has these) the CSV breaks Excel. | Use `csv.DictWriter` correctly (already done) but explicitly add `quoting=csv.QUOTE_MINIMAL` and test with adversarial column names. |
| R-06 | `mesh_silos/viz/map_html.py` | The SVG layout is a hand-rolled circle-and-arc with no zoom/pan, no node selection, no drilldown. For 6 silos it is readable; for 60 it is not. | Bundle Cytoscape.js (already in the Sprint 5 plan) **now**; ship a richer interactive map in Sprint 2. |
| R-07 | `mesh_silos/matching/orchestrator.py` lines 96-126 | Payroll / Art. 9 self-pair entries pollute `by_promotion()`. They show up as zero-side pairs and confuse `len(graph.all_pairs())`. | Separate "audit-only" entries from candidate pairs; expose `graph.pairs()` (real pairs) vs `graph.audit()`. |
| R-08 | `mesh_silos/matching/evidence_graph.py` | `to_dict()` is not idempotent — calling `by_promotion()` inside `to_dict()` re-computes; pair dicts are then mutated by reference. | Compute once, store, expose. |
| R-09 | `mesh_silos/profilers/stats.py` | `_LENGTH_BUCKETS` is a 6-tuple of strings; if a sample is exactly 4 chars it lands in `≤4`, 5 in `5-8` — but a 0-length string lands in `≤4`. Empty-string fields (`""`) are filtered upstream; if they weren't, they'd skew the histogram. | Document the contract; add a test for empty-string handling. |
| R-10 | `mesh_silos/cli.py` | Error messages don't carry a stable error code. Operators grep'ing production logs can't tell `value error` from `value error in connector registry`. | Add `MESH_E001` … `MESH_E_NNN` codes; print `[MESH_E001] no connector registered …`. |

### P2 — DX / operability

| ID | Where | Issue | Fix |
| --- | --- | --- | --- |
| D-01 | `mesh_silos/cli.py` | Every sub-command defaults to `cwd`-relative paths. Users running `mesh_silos weave` from anywhere get a `weave.json` in the wrong place. | Print the absolute resolved path on success. |
| D-02 | `tests/integration/test_cli.py:test_fixtures_then_verify` | The test uses `subprocess.run(...)` to spawn `python -m mesh_silos verify` and checks return code. This couples the test to stdout text. | Parse the JSON payload from `weave.json` to assert ≥ 6 MATCH. |
| D-03 | `mesh_silos/cli.py:cmd_weave` | The CLI prints `[weave] N candidate pair(s); M MATCH.` but the orchestrator already has `by_promotion()`. | Print the full promotion histogram. |
| D-04 | `mesh_silos/cli.py:cmd_init` | The "init" command creates `mesh_silos.json` *and* a stub README. If the user is not in a fresh dir, this writes noise. | Detect a pre-existing `mesh_silos.json` and refuse unless `--force`. |
| D-05 | `Makefile` | The `fixtures` target uses `$(PYTEST) -c "..."` which doesn't run anything — `-c` is "execute a string" but the string doesn't call `build()`. The `make fixtures` target is **broken**. | Replace with a tiny `scripts/build_fixtures.py` invoked via `$(PY) scripts/build_fixtures.py --out-dir $(OUT)/fixtures`. |
| D-06 | `Makefile` | `make demo` depends on `fixtures` but the recipe also calls `mesh_silos verify` and `mesh_silos check-air-gap` directly. Order is correct; description is not. | Add `make demo` that mirrors `verify`. |
| D-07 | `.github/workflows/ci.yml` (**removed**) | CI claimed "network off" (master prompt §13.7) but actually installed `pyarrow pyyaml` from PyPI — full internet access. | Resolved by removal: the hosted workflow is gone rather than fixed. The runtime air-gap is what ships and what the auditor checks; see `docs/LOOSE_ENDS.md`. |
| D-08 | `tests/integration/test_synthetic_bank.py` | `test_payroll_columns_are_excluded` extends the fixture with a payroll table but never cleans up its temporary dir before the test class. | Wrap with `tempfile.TemporaryDirectory()` as a context. |
| D-09 | All tests | No coverage measurement. We don't know whether the orchestration path is exercised at all by the test suite. | Add `coverage run scripts/run_tests.py && coverage report`; gate PRs on ≥ 85% line coverage on `mesh_silos/`. |
| D-10 | `mesh_silos/matching/orchestrator.py` | The orchestrator's on_progress callback prints `[weave] profiling 200 columns` etc. to stdout, but if a user pipes `weave.json` to `jq` the stdout noise breaks the pipe. | Send progress to **stderr**; keep stdout clean for data. |

### P3 — strategic / roadmap gaps

| ID | Where | Issue | Fix |
| --- | --- | --- | --- |
| S-01 | master prompt §14 / Sprint 2 | Only `IdentifierWorker` is implemented. The matching-by-content rule §2.4 demands name / address / amount / date workers. Until they ship, MESH_SILOS only finds identifier matches. | Implement `DistributionWorker` + `TemporalWorker` + `LateralWorker` + `StructuralWorker` in Sprint 2. |
| S-02 | master prompt §9 / Sprint 4 | The `id_crosswalk.csv` is a flat crosswalk. The brief asks for `golden_records.csv`, `translation_tables/{concept}.csv`, `validation_rules.yaml`, `temporal_windows.csv`, `fk_candidates.csv`. None shipped. | Build them in Sprint 2 once `LateralWorker` is in. |
| S-03 | master prompt §9 / Sprint 4 | No `dbt_project/`, no `federated_*.sql`, no `neo4j.cypher`, no Power BI / Tableau / Looker exporters. | Sprint 4. |
| S-04 | master prompt §2.10 | "Releases are GPG-signed" — we have a placeholder `tools/sign_release.sh` but it doesn't actually GPG-sign anything. | Implement in 0.2; pair with the Ed25519 audit-log signer. |
| S-05 | master prompt §3 | "Pure SMBs, public-sector entities (require ENS-alto, future work), real-time streaming use-cases (batch only)" — we don't say "no" anywhere in the README. | Add a "Limitations" section to the README. |
| S-06 | master prompt §13.5 | "Every SLM call site logs prompt + output + model version" — N/A Sprint 1 (no SLM). | Document the deferred rule in CHANGELOG. |
| S-07 | master prompt §17 | "When the user asks 'what's left?', read docs/LOOSE_ENDS.md" — we have it, but it has not been refreshed since Sprint 1. | Re-run the audit quarterly; refresh LOOSE_ENDS. |
| S-08 | master prompt §12 | "Not an AI agent. SLMs assist; they do not act." We don't say this anywhere. | Add to README + the website tagline. |
| S-09 | External | No PyPI package, no `pip install silos`. | Ship a `pyproject.toml`-driven release in 0.2; pin `>=3.11`. |
| S-10 | External | No Docker image, no reproducible build for air-gapped evaluation. | Add `Dockerfile` that pins deps, runs `mesh_silos verify` against the fixture, exports `out/`. |

### Bugs the integration test caught (and we accepted)

| ID | Where | Symptom | Status |
| --- | --- | --- | --- |
| F-01 | `mesh_silos/connectors/registry.py` | `urlparse("C:\\foo.csv").scheme` returns `"c"` — Windows drive letters mistaken for URI schemes. | Fixed (D-05 in current codebase). |
| F-02 | `mesh_silos/cli.py:cmd_verify` | Subprocess reports "No connector registered for scheme='sqlite'" because the CLI subprocess never imports the connector modules. | Fixed (added import-side-effect statements in `cli.py`). |
| F-03 | `mesh_silos/cli.py` | First version patched `socket.socket` (the class); broke `import ssl` because `ssl.py` subclasses it. | Fixed (now patches `socket.create_connection`). |
| F-04 | `mesh_silos/viz/map_html.py` | `import math` only inside one function; called from another → NameError. | Fixed (now imported at module top). |
| F-05 | `mesh_silos/matching/orchestrator.py` | `DistSignature` used without import inside `_profile_meta`. | Fixed. |
| F-06 | `tests/unit/test_connectors.py` | `tempfile.mkstemp` returns an fd the test never closes → Windows file lock → tear-down fails. | Fixed (now `os.close(fd)` immediately). |

## Coverage vs master prompt §16 acceptance

| §16 item | Status | Comment |
| --- | --- | --- |
| `mkdir` + `git init` | ✅ | |
| `pyproject.toml` | ✅ | with `[project.urls]` placeholders; Sprint 2 should fill |
| Package skeleton | ✅ | Sprint 1 modules complete; Sprint 2-6 stubs present |
| CLI commands | ✅ | 9 of 9 |
| Connectors | ✅ | 4 of 4 |
| `IdentifierWorker` | ✅ | |
| Naive orchestrator | ✅ | |
| CSV / Parquet exporters | ✅ | JSON also shipped |
| Synthetic bank fixture | ✅ | |
| 30+ tests | ✅ | 90 shipped |
| `make demo` produces 4 artefacts | ✅ | |
| `Makefile` with verify/test/demo/fixtures/clean | ⚠️ | `fixtures` target is broken (D-05) |
| `CONVERSATION_LOG.md` | ✅ | |
| `SETUP.bat` + `setup.sh` | ✅ | with one minor shell portability glitch (`-c` in Makefile) |
| `.github/workflows/ci.yml` | ➖ | removed (D-07); the gates run locally |

## Suggested 0.1 release checklist

In order, before tagging 0.1:

1. **B-01** fix `cmd_init` (≤ 30 min)
2. **B-05** add `--strict` to `verify` (≤ 1 hour)
3. **D-05** fix `make fixtures` (≤ 30 min)
4. **R-07** separate audit-only entries from real pairs (≤ 2 hours)
5. **R-10** error codes (≤ 1 hour)
6. **D-09** coverage ≥ 85 % gate (≤ 1 hour setup + tests)
7. **S-05** + **S-08** README limitations section (≤ 30 min)
8. Tag `0.1.0`; cut release notes from CHANGELOG.md; first GitHub
   Release; pin SBOM at the tag.

## Suggested Sprint 2 (post-0.1) priorities

1. **S-01** Distribution / Temporal / Lateral / Structural / Embedding
   workers — without them, the matching-by-content rule is not
   implemented, only asserted.
2. **S-02** golden_records.csv + translation_tables + validation_rules
   + fk_candidates + temporal_windows.
3. **R-01** streaming profiler.
4. **R-02** streaming Parquet connector.
5. **R-03** incremental signature cache.
6. **R-04** per-connector isolation in the orchestrator.
7. **S-09** PyPI release.
8. **S-04** GPG-signed release artefacts.

## Summary

Sprint 1 is **honest scaffolding**: it compiles, the demo passes, the
tests are green, and the §16 acceptance items are mostly met. But
the matching-by-content rule — the single most important rule in the
master prompt — is currently implemented by *one* worker that only
fires on identifier matches. That is enough to win the demo, but
not enough to win a real bank's data catalogue.

The path forward is **Sprint 2**: ship the other workers, the
incremental cache, and the streaming connectors. Until then, treat
the 0.1 tag as "alpha, design-review only", not "ship to
production".
