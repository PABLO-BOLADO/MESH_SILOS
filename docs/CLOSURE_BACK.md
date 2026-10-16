# Closure — BACK band (MESH_SILOS)

**Date:** 2026-10-16 · **Branch:** `main` · **Base:** `b27df96`
**Band:** BACK (see `AGENTS` frontier: `mesh_silos/**` except the front's generated
files, plus `tools/`, `tests/`, `scripts/`, `Makefile`, `pyproject.toml`,
`mesh_silos.spec`, and the back-owned docs).

This document is **written first and updated after every phase**, so an
interruption still shows where the work stopped. Provenance is marked:

- `[M]` — measured by this band, on this machine, in this session.
- `[A]` — read from the tree or another document, cited `file:line`.

---

## STATUS

| Phase | State |
| --- | --- |
| B0a — CLI↔server link | **DONE** (commit `04d9298`) |
| B0b — engine type in `/api/graph` | **DONE** (commit `04d9298`) |
| A0 — coverage + `ci.py all` | **DONE** (baseline recorded; red is a wall-clock step, see below) |
| A0b — D/E end-to-end | **DONE** |
| B1 — real-engines fixture | **DONE** (commit `38257e0`) |
| C6 — per-route health | **DONE** (commit `28d9466`) |
| H — i18n backend | **DONE** (commit pending) |
| I — live-engines E2E | **DONE** (commit pending) |

_(This table is rewritten at the end of every phase.)_

---

## DECISIONS

### D-01 (B0a) — the link contract: startup hydrates the registry AND `/api/graph` reads the on-disk weave

**Decided:** both halves, at **startup**, in `mesh_silos/backend/app.py`.

**Why.** The two registries are the defect (`docs/APPLIANCE_AUDIT.md` §2.1,
`[A]`): the CLI writes `mesh_silos.json` + `out/weave.json`; the server's
`ProjectState` was populated **only** by `POST /api/silos`
(`mesh_silos/backend/state.py`, sole mutator `register_silo`), and `/api/graph`
was built **only** from a run the server itself had served
(`mesh_silos/backend/jobs.py`). Measured consequence: a fully-woven project
answered `/api/silos -> total: 0` and `/api/graph -> nodes: 0, edges: 0`.

Doing it at **startup** rather than inside the `/api/graph` handler keeps the
rule in one place and makes every consumer agree: once hydrated,
`candidates_json_path` is set, so `/api/pairs`, `/api/graph`, `/api/artifacts`
and `/api/compliance` all read the same on-disk run. A served weave always
**wins** — hydration never overwrites state a job already set, so API-woven and
disk-hydrated runs cannot disagree about which crosswalk is shown.

**Read from:** `$MESH_PROJECT_ROOT`, else the configured data root(s). The
**install root is deliberately not** a candidate: loading a checkout's own
`mesh_silos.json` into every test process is a side effect nobody asked for.

**Alternative discarded:** a pure read-through inside `/api/graph` (no state
mutation). Rejected because it would leave `/api/silos` empty (the front's
Sources screen) and would have to be repeated in `/api/pairs`, `/api/artifacts`
and `/api/compliance` — four copies of one rule.

**Security note:** hydration trusts the registry the operator's own CLI wrote,
at the same trust level the CLI already has (the CLI enforces no data root
either). It opens nothing new: reading the registry and a weave JSON is not a
connection, and a later weave validates by opening the connector exactly as the
CLI does.

### D-02 (B0b) — the engine label is derived from the URI scheme, not a second list

**Decided:** add `engine` to each `/api/graph` node, derived from the silo's URI
scheme (and, for a SQLAlchemy DSN, its dialect). Documented shape in the section
below. Lives in `mesh_silos/backend/app.py` (the map) and is attached by
`mesh_silos/matching/relationship_graph.py` (the node shape).

**Why.** The front needs to colour/label nodes by **engine** and the concept did
not exist in the payload (`docs/APPLIANCE_AUDIT.md` §2.3, `[A]`). Deriving from
the scheme means a newly registered connector reports its own name instead of
falling into a hardcoded list that drifts.

---

## B0b — exact payload shape (for the front band)

`GET /api/graph` → each entry of `nodes[]` and `bridges[]` gains:

```jsonc
{
  "id": "crm.customers.dni",
  "silo": "crm",
  "schema": "",
  "asset": "customers",
  "columns": 3,
  "concepts": ["dni"],
  "silos_reached": ["bank", "crm"],
  "is_bridge": true,
  "row_count": 40,
  "engine": "csv"          // <-- NEW: short, stable, lowercase
}
```

- **Field:** `engine` (string, always present; `""` only if the node's silo is
  not resolvable, which does not happen for a node built from a registered silo).
- **Where:** every object in `nodes[]` and `bridges[]`.
- **Legend:** `summary.engines` is `{engine_label: node_count}` over all nodes.
- **Possible values (measured/derived from the connector registry):**
  `csv`, `json`, `parquet`, `xlsx`, `sqlite`, `mongo`, `postgres`, `mysql`,
  `mssql`, `oracle`, `duckdb`, `trino`, `redshift`, `snowflake`, `bigquery`,
  `databricks`, or the bare scheme/dialect for anything newer. A bare file path
  is inferred from its extension; `sqlalchemy+postgresql+psycopg://` → `postgres`.

---

## B0a — CLI↔server link: acceptance numbers

Measured `[M]` on a project the **CLI** built (two CSVs sharing `dni`/`email`,
`silo add` × 2 + `weave`), with the server started on it in a **fresh process**
and **no server-side weave**:

| Quantity | Before (brief / `docs/APPLIANCE_AUDIT.md` §2.1) | After |
| --- | --- | --- |
| `/api/silos` `total` | 0 | **2** |
| `/api/overview` silos | 0 | **2** (7 columns, 40 rows) |
| `/api/graph` `nodes` | 0 | **2** |
| `/api/graph` `edges` | 0 | **3** (3 concepts) |
| `/api/silos` payload | — | 0.34 KB |
| `/api/graph` payload | — | 1.13 KB |

`summary.engines` = `{"csv": 2}`. Pinned by
`tests/integration/test_state_registry_link.py` (5 tests).

The test runs the real CLI and a real server in **subprocesses**, so it cannot
pass by importing the product's own helper and agreeing with itself.

---

## A0 — gates

### Baseline on the merged `main` (`b27df96`), measured `[M]`

`pytest tests -q`:

```
1946 passed, 22 skipped, 2 xfailed, 481 subtests passed in 237.18s (0:03:57)
```

`python -m coverage report --fail-under=83` (with `COVERAGE_FILE` under
`%TEMP%\silos-back\` so the other band's `.coverage` is not clobbered):

```
TOTAL                                                   9965   1635    84%

6 empty files skipped.
COV_EXIT=0
```

`python tools/_verify_csp.py` → **EXIT 0** (15 hashes, 0 blocked, 10 routes OK).
`python scripts/build_ui.py --check` → **EXIT 0** (119 files, 2689.9 KB).

`python tools/ci.py all` → **EXIT 1**, and the one red step is `budget`:

```
PASS  lint  (exit 0)
PASS  unit  (exit 0)
PASS  integration  (exit 0)
FAIL  budget  (exit 1)
```

`budget` measures **wall time** and is the load-sensitive step. Re-run in
isolation twice, with the tree quiet:

| Where | ms / 1k rows | ceiling | verdict |
| --- | --- | --- | --- |
| inside `ci.py all` (suite + other band active) | 539.0 | 400 | FAIL |
| isolated, run 1 | 194.6 | 400 | PASS |
| isolated, run 2 | 195.8 | 400 | PASS |

So the red is **contention, not a regression** (a ~2.8× factor that disappears
when the tree is quiet). This is not a SKIP — it is a real FAIL of a wall-clock
step. Recorded as-is rather than silenced; see BLOCKERS.

_(The final run after all phases is recorded at the end.)_

## A0b — D/E end-to-end, measured `[M]`

Run against the **real server** in fresh subprocesses (system-identity mode, no
token anywhere).

| Check | Result |
| --- | --- |
| Starts and is usable with **nothing configured** (no login) | `GET /healthz` **200**, `GET /api/silos` **200**, `POST /api/review` **201** — no `Authorization` header |
| Identity in the audit trail is the **OS** (user + host) | `POST /api/review` → `reviewer: PABLO_BOLADO\PABLO_BOLADO`; the signed `review.decision` entry in `/api/audit` carries the same `reviewer` |
| Air-gap enforced | `GET /version` → `outbound_network_blocked: true`; `GET /air-gap` → `air_gap_enforced: true`, **5** entry points patched, probe vectors all `blocked: true` |
| A **non-allowlisted destination is refused** | no allowlist: `93.184.216.34:80` → `AirGapViolation`. With `MESH_EGRESS_ALLOW=10.20.0.0/16:5432`: `10.20.1.5:5432` → reached the OS (`OSError:TimeoutError`, allowed by policy), `10.20.1.5:9999` → `AirGapViolation` (port not allowed), public IP → `AirGapViolation` |
| `MESH_ALLOW_NETWORK=1` reported as an open hatch | `GET /version` → `outbound_network_blocked: false`; `GET /air-gap` → `escape_hatch: "MESH_ALLOW_NETWORK=1"`, `air_gap_enforced: false` |

Pinned by the existing `tests/integration/test_egress_allowlist.py` (15 tests) and
`tests/integration/test_production_regressions.py`; the no-login path by
`tests/integration/test_role_matrix.py::test_system_identity_mode_answers_without_a_token`.

---

## B1 — real-engines fixture: acceptance numbers

`mesh_silos/fixtures/real_engines/{__init__,build}.py` — no Internet, no servers,
deterministic. Pinned by `tests/integration/test_real_engines_fixture.py` (5
tests), against the **real server** in a fresh subprocess.

| Quantity | Measured `[M]` |
| --- | --- |
| distinct engines built | **3** — `csv`, `parquet`, `sqlite` |
| engines skipped | **1** — `duckdb` (driver not installed; see BLOCKERS B-01) |
| tables written | **4** — `clientes.csv`, `polizas.parquet`, `proveedores`, `puente` |
| silos registered via the API | **3** (URIs `csv:`, `parquet:`, `sqlite:` — no `data/` prefix) |
| candidate pairs | **24** |
| graph nodes / edges | **4 / 4** |
| **pairs crossing engines** | **3** (≥ 1 required) |
| **bridges** | **3** (`csv_bank.clientes.csv`, `parquet_ins.polizas.parquet`, `sqlite_erp.puente`) |

The bridge case is real: `sqlite_erp.puente` holds a person `dni` (linking it to
the csv and parquet silos) **and** a company `nif` (linking it to `proveedores`
in its own silo), so it reaches two silos other than its own. The shared `dni`
also makes the csv and parquet tables bridges under the same definition.

`synthetic_bank` and `public_data` are **untouched** — this is an addition.

---

## C6 — per-route health: the exact contract for the front band

`GET /api/health/routes` — authenticated, any role (`_AUTHENTICATED` row in
`ROLE_MATRIX`).

```jsonc
{
  "ok": false,
  "checked": 7,
  "unhealthy": 2,
  "routes": [
    {"path": "/api/overview",   "ok": true,  "detail": "2 silo(s) in state"},
    {"path": "/api/silos",      "ok": true,  "detail": "2 silo(s) in state"},
    {"path": "/api/pairs",      "ok": false, "detail": "unreadable crosswalk (JSONDecodeError)"},
    {"path": "/api/graph",      "ok": false, "detail": "unreadable crosswalk (JSONDecodeError)"},
    {"path": "/api/artifacts",  "ok": true,  "detail": "5 file(s) in out"},
    {"path": "/api/audit",      "ok": true,  "detail": "signed log api-audit.jsonl present"},
    {"path": "/api/compliance", "ok": true,  "detail": "no API decisions recorded yet"}
  ]
}
```

- `routes[].path` — the API route the panel reads (the same string the UI fetches).
- `routes[].ok` — that route's health; `routes[].detail` — a one-line reason.
- `ok` — AND over `routes[].ok`; `unhealthy` — the count of failures.
- **Front rule:** a panel is _verified_ iff **its own** route's entry is `ok`.
  This replaces the single probe to `/api/overview`, which marked every page from
  one route's answer.

Proven with a route that is **genuinely down**: point the crosswalk at a corrupt
file and `/api/pairs` really returns 500, while the report marks exactly
`/api/pairs` and `/api/graph` down and `/api/overview` stays healthy; point it at
a good file and the report flips back to `ok: true`. Pinned by
`tests/integration/test_route_health.py` (4 tests).

---

## H — i18n backend: acceptance numbers

`mesh_silos/i18n/__init__.py` gains `current_lang()` (``$MESH_LANG``, default
`en`, unknown falls back to `en`), `catalogue()`, `flat_keys()` and `tp()` (named
placeholder interpolation). Catalogues `en/messages.json` and `es/messages.json`.

| Quantity | Measured `[M]` |
| --- | --- |
| keys **used** by the product (AST scan of `t()`/`tp()`) | **22** |
| keys **defined** per catalogue (`en`, `es`) | **25** each, identical sets |
| externalized surfaces | API errors (11 keys), compliance document titles (3), CLI messages (8) |
| defined-but-unused keys | 3 (`app.tagline`, `verify.ok`, `verify.fail`) — declared in the test |

The **surfaces** are named, and what is _not_ translated is named too:

- **API errors** — `errors.<name>`: the 401 detail messages, the 404s for an
  unknown silo / user / job, the artefact-name and path-traversal guards, the
  “no artefacts yet” and “no silos registered” messages, and the connector-URI
  error. English output is byte-identical to before, so the tests that assert it
  (`test_disclosure_bounds`, `test_tls_path_boundary`) are unaffected.
- **Compliance document titles** — `compliance.titles.{dpia,dpa,ens}`.
- **CLI output** — `cli.*`: `init` (created / kept), `silo add`, `weave`
  (no project / no silos / done) and `Missing source`.
- **Not translated, on purpose:** internal identifiers, JSON keys, error codes
  (`MESH_E007`), promotion labels (`MATCH`), silo/column names, and anything
  that is a backend↔frontend wire contract.

**The gate:** `tests/unit/test_i18n_catalogue.py` (6 tests) AST-scans
`mesh_silos/` for every `t("…")`/`tp("…")` call and fails when a used key is
missing from **either** language, when the two catalogues disagree about which
keys exist, when the scan finds implausibly few keys, when a newly-unused key is
not declared, or when a key's `{placeholders}` differ between languages.

---

## I — live-engines end-to-end: acceptance numbers

`python tools/ci.py live` (alias `make e2e-live`) → `tools/_live_engines_e2e.py`.
The whole product in one sweep: **register → weave → decide (review + direction)
→ export → verify the artefact set → uninstall → measure the residue**, against
SQLite / CSV / Parquet / DuckDB **always** and PostgreSQL / MySQL / MongoDB
**when reachable**.

Measured `[M]` on this machine (no Docker running):

| Check | Result |
| --- | --- |
| engines exercised (file) | **3** — `csv`, `parquet`, `sqlite` |
| engines `[MISSING]` | **3** — `postgres` (connection timeout), `mysql` (WinError 10061), `mongo` (pymongo not installed) |
| silos registered via the API | **3** |
| candidate pairs | **24** |
| graph nodes / edges / bridges | **4 / 4 / 3** |
| pairs crossing engines | **3** |
| **artefacts produced vs declared** | **12 / 12** (`PRODUCED_BY_EVERY_PATH`) — none missing |
| **residue after `uninstall`** | **0** files under `out/` + `.silos/` (measured) |
| audit chain verifies at the end | **yes** (`SignedAuditLog.verify` → ok, > 0 entries) |
| egress report | a non-allowlisted destination is **refused** (guard vectors all blocked) |
| exit code | **3 (SKIP)** — no live server was reached, so the live property was not proven |

Every file-engine check is `[OK]`; the sweep is a real end-to-end run, not a
smoke test.

### The gate is opt-in and SKIP-safe

- **Not** in `ci.py all` nor `make verify` — a suite that needs Docker must not
  turn a machine without it red.
- `tools/ci.py live` returns the step's exit code, so a machine without servers
  gets **exit 3 = SKIP**, printed as `SKIP` and never as `PASS`.
- Pinned by `tests/unit/test_ci_live_gate.py` (5 tests): `live` is a step, is not
  in `ALL_STEPS`, `SKIPPED == 3`, and `report()` labels 3 as SKIP (never PASS).

**Honesty (goal §I5):** every unavailable server is `[MISSING]` with its reason,
is not counted as exercised, and the engine count drops. Nothing is estimated.

### B-02 (I) — the live engines were not exercised on this machine

Postgres, MySQL and MongoDB are all `[MISSING]` here: Docker is not installed
(removed on 2026-10-11 by the operator's request, see the machine notes) and
`pymongo` is absent. The sweep **ran** and every file-engine check passed; the
_live_ property is unproven and reported as such. To exercise it: bring up the
three containers (the recipe is in `tools/_verify_real_db_engines.py`'s docstring,
plus `mongo:7` on port 57017) and re-run `python tools/ci.py live` — it will then
exit 0 and count the engines it reached. No code change is needed.

---

## BLOCKERS

### B-01 (B1) — DuckDB silo not built: the `duckdb` package is not installed

`mesh_silos/fixtures/real_engines/build.py` builds a DuckDB silo **only when the
`duckdb` driver is importable**. On this machine it is not
(`importlib.util.find_spec("duckdb")` → `None`), so the fixture reports
`skipped: {"duckdb": "the duckdb package is not installed (optional extra)"}`
and the engine count is **3**, not 4.

**What is needed:** nothing from the front band. Either approve adding the
`duckdb` dependency (it is already an opt-in extra in `pyproject.toml`:
`[project.optional-dependencies] duckdb`), or accept 3 file engines as the
no-server baseline. The builder is written to add the DuckDB silo with **no code
change** the moment the driver is present.

**Status:** not blocking — the fixture degrades honestly and pins it. The live
engines (Postgres / MySQL / Mongo) are the opt-in `tools/ci.py live` suite, and
Docker is not installed on this machine, so they report `[MISSING]` there.

---

## NOT TOUCHED (frontier proof)

_(filled at the end)_
