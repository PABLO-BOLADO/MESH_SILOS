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
|---|---|
| B0a — CLI↔server link | in progress |
| B0b — engine type in `/api/graph` | in progress |
| A0 — coverage + `ci.py all` | pending |
| A0b — D/E end-to-end | pending |
| B1 — real-engines fixture | pending |
| C6 — per-route health | pending |
| H — i18n backend | pending |
| I — live-engines E2E | pending |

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

_(filled after the test runs)_

---

## A0 — gates

_(filled after the gate run)_

---

## BLOCKERS

_(none yet)_

---

## NOT TOUCHED (frontier proof)

_(filled at the end)_
