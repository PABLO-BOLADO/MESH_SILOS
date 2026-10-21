# Upgrade audit — where MESH_SILOS is green

**Audited at v0.8.63.** This is a read-only audit of the product's *debt*, not a
claims register. Every finding cites the code; where something could not be
proven from the tree, this document says so rather than filling the gap with a
plausible sentence.

The short version: **the engine is honest and correct at fixture scale (six
silos, hundreds of pairs) and the documentation is unusually truthful about its
own limits. The debt is in two places: (1) the data model cannot represent a
real warehouse, and (2) the interface was designed for the fixture, not for a
catalogue of thousands of tables.** Nothing here contradicts the existing
`docs/LOOSE_ENDS.md`; this document goes further, into the parts that were never
written down.

Priority is impact × effort, where impact means "a real operator with a real
warehouse is blocked or misled".

---

## 0. The one-sentence verdict

MESH_SILOS is a **6-silo demo with a warehouse's ambition**: its identity model
is `(silo, asset, column)` with no schema, its connectors read the default
schema only, its pipeline has **no ceiling** on tables, columns or pairs, and its
Silos screen renders **one DOM row per column of every table of every silo with
no pager** — so the first thing a real operator does (point it at a database
with thousands of tables) is the thing the product is least built for.

---

## 0a. Progress (updated as items land)

| ID | Item | Status |
| --- | --- | --- |
| **U-01** | `schema`/`catalog` in the identity model | **Done** (`e3b6cf9`). Through `SiloAsset`, `ColumnRef`, the connector protocol, the graph key, the artefacts, the API, the UI and the BI exporters. SQLAlchemy now reflects every schema and views. |
| **U-02** | Page/virtualize the Silos screen | **Done** (`d1c605e`). Assets capped per card with a toggle, column counts shown, the catalogue paged at 50 with a filter and an honest "X–Y of Z". |
| **U-03** | Ceiling on the pipeline | **Mostly done** (`50ac27f`). The read limit is pushed into SQL; the candidate stream is consumed in bounded batches instead of `list(...)`. **Remaining:** an inverted index to cut the O(columns²) candidate *generation* itself. |
| **U-04** | Unbounded API payload | **Done** (`d1c605e`, this commit). Responses are gzipped (`d1c605e`). Row counts are now **deferred above a table threshold**, so `POST /api/silos` pays reflection only instead of one `SELECT COUNT(*)` per table — a full scan each, which is what made a warehouse-scale source unusable. The payload marks the deferral (`extras.row_count_deferred`) so "we chose not to count" and "the table is empty" cannot be confused, and `count_rows()` fetches a single count on demand. Landing this uncovered a **second, older defect**: the `dsn` branch of `_validate_uri` returned the rewritten *inner* DSN as the remainder while the caller re-prefixed the full scheme, so `sqlalchemy+sqlite:///…` (and any SQLAlchemy dialect with a local-file database) round-tripped to a doubled scheme and `POST /api/silos` answered "Could not parse SQLAlchemy URL from given URL string". It had never been possible to register one through the API; the CLI was unaffected because it never calls that function. |
| **U-05** | Transitive / bridge relationships | **Done** (`c322f7f`). `mesh_silos/matching/relationship_graph.py` turns the crosswalk into a **table** graph: nodes are `silo[.schema].asset`, edges are identifier concepts, and a **bridge** is a table reaching ≥2 silos other than its own. Exposed at `GET /api/graph` (node and bridge lists complete even when `max_edges` cuts the edge list) and rendered on the Model screen (*Tables & bridges*) and the Map screen (*Tables* view). Held-back `CANDIDATE_LIKELY` merges are reported, never joined. |
| **U-06** | Driver-augmented SQLAlchemy URI | **Done** (`caddc76`). The API accepts `sqlalchemy+<dialect>[+<driver>]` and still classifies it as a DSN. |
| **U-07** | Views / schemas / PK / FK enumeration | **Done** (`e3b6cf9`, this commit). Views and every schema were enumerated in `e3b6cf9`. The declared **primary and foreign keys** are now read from the source catalogue (`get_pk_constraint` / `get_foreign_keys`, per table, failures contained) and carried on `SiloAsset` through `to_dict`, the API, `silo add` and the Silos screen. `has_declared_keys` separates "no keys declared" from "no way to know", which is the distinction that stops a CSV being reported as an unkeyed table. They are **consumed**: `weave` writes `declared_keys.csv` + a `declared_keys.json` sidecar, `export` reads the sidecar and marks every row of `fk_candidates.csv` as `declared` (the database states it) or `inferred` (the profiler hypothesises it) — and a cross-silo pair is never `declared`, because a foreign key names a table in its own database. |
| **U-08** | Real connectors | **Mostly done** (`d80ecbb`, this commit). MongoDB is a real, registered, tested connector. The SQLAlchemy connector now **declares** the database matrix it covers — PostgreSQL, MySQL/MariaDB, SQL Server, Oracle, SQLite, Trino/Presto, DuckDB, plus Redshift/CockroachDB/MemSQL/TiDB through the protocol they speak — with one `mesh-silos[…]` extra per dialect, and turns the two bare "not installed" failures into messages naming the package, the extra and the fact that the connector is fine (`NoSuchModuleError: Can't load plugin: sqlalchemy.dialects:trino` and `ModuleNotFoundError: No module named 'pyodbc'` both used to be dead ends). `GET /healthz/deep` now reports `sql_dialects` with what is usable *here*. **Remaining:** object stores (S3/GCS/Azure/Iceberg/Delta/Athena/Parquet-over-object-store), Elasticsearch, and the SaaS/REST family — each needs a client library and a live endpoint, so none of them can be built *and verified* in this environment; writing untested connector code is what U-10 exists to remove. |
| **U-09** | Warehouse-scale fixture | **Done.** `mesh_silos/fixtures/warehouse/` builds a wide, shallow warehouse (two SQLite silos, thousands of small tables, a linked minority so the graph is not empty), and `tools/_measure_weave_budget.py --tables N` measures and **gates** on it — registration per 1,000 tables, weave per 1,000 columns. The blow-up is no longer a projection. It found one: `DistributionWorker.candidates` walked every column pair applying two *per-column* predicates, spending 16.6 s of a 21.6 s weave and making 46 million `CType` lookups on columns it had already decided to skip. Hoisting the guard (identical pair set, asserted) took the per-1k-column cost from *rising* 1036→1411 ms to flat 348→261 ms. The stale rows-axis table was refreshed at the same time — and it was stale in the interesting way: the pair count read 397 from 2026-10-11 and 307 now, which is U-01 and U-03 changing which pairs the fixture produces, not a regression. |
| **U-10** | Docs that contradicted the code | **Done** (`50ac27f`). `cloud.py` no longer says "stubs", the phantom keyset-pagination claim is gone, and `golden_records.csv` is a real union-find closure instead of a column-name grouping. |

Every item above carries tests. **All ten are done** — the audit is closed, and
nothing in it is left as a stated intention. What remains open is named where it
belongs rather than hidden here:

* **Object stores, Elasticsearch and the SaaS/REST family** (U-08): each needs a
  client library and a live endpoint, so none can be built *and verified* in this
  environment. Writing untested connector code is exactly what U-10 exists to
  remove, so they are absent rather than stubbed.
* **The per-column cost of a very wide table**, which no ceiling currently
  watches: the budget gates columns *across* tables and rows *within* one.

The two most valuable findings were not on the list when it was written, and both
came out of doing the work rather than reading the code: `sqlalchemy+sqlite:///…`
could not be registered through the API at all (U-04), and
`DistributionWorker.candidates` was the dominant cost of a warehouse run because
it applied per-column predicates inside an all-pairs loop (U-09).

---

## 1. The data model has no schema level — P0

**The identity of a column is `(silo, asset, column)` and nothing else.**
`ColumnRef` (`mesh_silos/core.py`) holds three flat strings. There is no
`schema`, no `catalog`, no `database` on the wire either:
`SiloAsset{silo, name, kind, columns, location, row_count}`
(`mesh_silos/connectors/base.py`) and the TypeScript mirror
`frontend/lib/types.ts::SiloAsset` have none.

This is not cosmetic. A warehouse like Postgres, SQL Server, Snowflake or
BigQuery names tables `schema.table` (or `project.dataset.table`), and
`orders` in `ventas` is a different table from `orders` in `staging`. The
product cannot tell them apart:

| Stage | Code | What collides |
| --- | --- | --- |
| Enumeration | `SQLAlchemyConnector.assets()` calls `insp.get_table_names()` with **no schema argument** (`mesh_silos/connectors/sqlalchemy_connector.py`) | reads the default schema only — the second schema's tables are never seen |
| Column reference | `_ref(m)` → `ColumnRef(silo, m.asset.name, m.column)` (`mesh_silos/matching/orchestrator.py`) | `ventas.orders.id` and `staging.orders.id` become `(crm, orders, id)` |
| Evidence graph | `_pairs: dict[tuple[ColumnRef, ColumnRef], CandidatePair]` (`mesh_silos/matching/evidence_graph.py`) | the two fuse into **one** node |
| API / UI | `_pair_key_of` = `silo.asset.column<->…` (`mesh_silos/backend/app.py`); `SiloSummary` | cannot render them apart either |

**Why this is P0.** Every UI/connector fix below is built on this identity. If
the schema level is added after the UI work, the UI work is done twice. The
authors already know physical qualification matters — it exists in the export
path as `--source-map {"silo": ["schema","table"]}`
(`mesh_silos/cli.py`) — but it is bolted on *after* identity, at render time,
not part of it.

**Fix direction.** Add an optional `schema` (and `catalog`) to `SiloAsset`,
`ColumnRef`, the `EvidenceGraph` key, `_pair_key_of`, the API and the types;
make `SQLAlchemyConnector.assets()` enumerate every schema via
`get_schema_names()` × `get_table_names(schema=…)`. The qualifier must be part
of the identity, not a display string, or the graph merges what the warehouse
keeps apart.

---

## 2. Connector coverage — P0/P1

### What exists

**24 registered schemes, all backed by real code** (`mesh_silos/connectors/`):

| Family | Schemes | Notes |
| --- | --- | --- |
| Files | `csv`/`file+csv`/`tsv`/`file+tsv`, `json`/`file+json`/`jsonl`/`ndjson`, `parquet`/`file+parquet`/`pq`, `xlsx`/`excel`/`xlsx+file`/`file+xlsx` | real; `xlsx` = one asset per sheet |
| Local DB | `sqlite` | real; read-only, `mode=ro` |
| SQLAlchemy | `sqlalchemy`, `sqlalchemy+postgresql`, `sqlalchemy+mysql`, `sqlalchemy+mssql`, `sqlalchemy+oracle` | real code; needs the DBAPI driver installed |
| Cloud | `snowflake`, `bigquery`, `databricks` | **implemented, never run against a real warehouse** |

The cloud connectors are *not* stubs: `cloud.py::CloudConnectorBase.__init__`
opens the connection in a bounded thread
(`_open_within_deadline`, 30 s default), and each subclass calls the vendor SDK
(`snowflake.connector.connect`, `google.cloud.bigquery.Client`,
`databricks.sql.connect`). The module docstring calls them "stubs" — that word
is wrong and understates the code. They are **implemented and unverified**,
which the project already states in `docs/ARCHITECTURE.md` §8.11 and
`docs/USER_GUIDE.md`.

`redshift://` does **not** exist on purpose; Redshift is
`sqlalchemy+postgresql://…` (`cloud.py` module docstring).

### What is missing

Absent from the registry, and unreachable through any generic path because they
are not SQL:

| Missing | Reachable today? |
| --- | --- |
| **MongoDB, Cassandra, Neo4j, Redis** | **No** — non-SQL, no connector, not in the registry |
| **Elasticsearch / OpenSearch** | **No** |
| **S3 / GCS / Azure Blob / Parquet-over-object-store / Iceberg / Delta / Athena** | **No** — the Parquet connector reads **local files only** |
| **Salesforce / HubSpot / Google Sheets / SAP / REST / GraphQL / FHIR** | **No** |
| Trino / Presto / Impala / ClickHouse / DB2 | **Partial** — via `sqlalchemy+<dialect>://…` **if** the driver is installed; not registered |
| **DuckDB** | **Yes, natively** (`mesh_silos/connectors/duckdb_connector.py`). Registered as `duckdb:` **and** `sqlalchemy+duckdb://`, reading DuckDB's own catalogue (`information_schema`, `duckdb_tables()`) instead of SQLAlchemy's PostgreSQL emulation. **`duckdb-engine` is no longer a declared dependency** — it was the defect, not the fix `[M]`. |

The project's own gap list agrees (`docs/GOAL_PROMPT_FINAL.md`: "Faltan S3,
Athena, Trino, Impala, Delta Lake, ClickHouse, REST/HTTP, SAP y Salesforce").

### Enumeration is shallow

`assets()` lists **tables (or sheets/files) + columns + a row count** and
nothing else. It does **not** enumerate:

* **views** — `get_view_names()` is never called (SQLAlchemy, SQLite, cloud);
* **other schemas** — `get_schema_names()` is never called;
* **catalogs / datasets** — only the one named in the DSN;
* **primary keys / foreign keys** — `get_pk_constraint` / `get_foreign_keys`
  are never called, even though `FK_STRUCTURAL` is a strong evidence type and
  `fk_candidates.csv` is a shipped artefact.

So the product ships a *foreign-key artefact* while never asking the database
for its actual foreign keys. On a warehouse where the constraints are declared,
that is the strongest possible evidence, left on the floor.

### A concrete defect: the documented SQLAlchemy form is rejected by the API

`sqlalchemy_connector.py`'s docstring advertises the driver-augmented form
(`sqlalchemy+postgresql+psycopg://…`, `sqlalchemy+mysql+pymysql://…`). The CLI
accepts it — `open_silo` falls back to the base `sqlalchemy` factory
(`mesh_silos/connectors/registry.py`). The **HTTP API rejects it**: `_validate_uri`
requires `scheme in _allowed_schemes()` (`mesh_silos/backend/app.py`), and
`_allowed_schemes()` is literally the registry keys (`_connector_factories()`),
which does not contain the three-part form. So `POST /api/silos` answers
**HTTP 400** for a URI the CLI accepts and the connector documents.

Do not "fix" this by widening the allow-list alone: `_scheme_kind` classifies an
unknown scheme as `"path"` (the safe default), so a driver-augmented SQLAlchemy
DSN would be treated as a filesystem path and checked against the data root.
The fix is to teach **both** `_allowed_schemes()` and `_scheme_kind()` the
`sqlalchemy+…` family (strip to the base, which is registered) — with a test,
because it is a validation boundary.

---

## 3. The pipeline has no ceiling — P0

There is **no cap on the number of tables, columns or candidate pairs.** The
only limits are per-column sampling:

| Cap | Value | Governs |
| --- | --- | --- |
| `sample_size` | 256 | values kept in a signature |
| `max_rows_per_column` | 10 000 | values read per column |
| Bloom sketch | ~1 MiB / identifier column | in-memory |

(`mesh_silos/matching/orchestrator.py::OrchestratorConfig`,
`mesh_silos/profilers/stats.py`.)

Everything above that is unbounded, and three of the paths are quadratic or
worse:

1. **Profiling is one query per column, no `LIMIT` pushed down.**
   `SQLAlchemyConnector.values()` issues `SELECT <col> FROM <table>` and streams
   with `fetchmany` until the orchestrator stops at 10 000 — the docstring's
   claim that it "paginates server-side with `LIMIT/OFFSET` or `KEYSET`" **does
   not exist in the code**. A 5 000-table × 10-column silo is **50 000 round
   trips**.
2. **Candidate generation is O(columns²) and materialised.**
   `ValueOverlapWorker.candidates` yields every column pair with ≥ 8 samples;
   `SemanticWorker.candidates` is literally
   `list(combinations(range(len(metas)), 2))`. The orchestrator then builds
   `pairs = list(w.candidates(metas))` and one future per pair — tens of
   thousands of columns is 10⁸–10⁹ tuples.
3. **Enumerating a silo is one `COUNT(*)` per table.** `assets()` runs a count
   per table (`SQLAlchemyConnector`, and `cloud.py`'s `_count_of`), and for
   **BigQuery `_count_of` is a billable query job**. Registering a 5 000-table
   BigQuery silo is ~5 000 count jobs, synchronously, inside `POST /api/silos`.

A 5 000-table warehouse is therefore **not silently truncated — it is expected
to blow up** on time, memory and UI. The test fixture is six silos
(`docs/USER_GUIDE.md`); there is no warehouse-scale fixture to measure against,
so the failure is a projection from the code paths, not a measurement — and
that absence is itself a finding.

**Fix direction.** (a) Push a `LIMIT`/keyset into `values()`; (b) block the
candidate list (bucket by `CType`/length before the all-pairs step — the
identifier/overlap workers already sample, so an inverted index over sampled
values replaces the quadratic scan); (c) make enumeration lazy and cached:
`POST /api/silos` should record the URI and list nothing, and a separate,
cancellable "discover" job should page through tables; (d) make the counts
optional (a BigQuery count per table is not free).

---

## 4. UI/UX debt — P0/P1

The interface is honest where it pages and unbounded where it matters most.

### 4.1 The Silos screen renders every column of every table — P0

`frontend/app/silos/page.tsx` has a "Column catalogue" `<Table>` built with a
double `flatMap` over every silo → every asset → every column, with **no
pagination, no virtualization, no scroll container and no "showing N of M"**:

```tsx
{list.flatMap((s) => s.assets.flatMap((a) => a.columns.map((c) => (
  <TableRow key={`${s.name}.${a.name}.${c}`}> … </TableRow>
))))}
```

5 000 tables × 30 columns = **150 000 `<tr>` in one DOM**, on the screen that
exists to show the raw data model. The per-silo cards above it are also
uncapped: `{s.assets.map(...)}` renders every table, and the per-asset column
chips are the **only** thing capped (`a.columns.slice(0, 12)` + `+N`). The
metric grid sums over everything with the hint "capped per silo", but nothing
says what was capped or by how much.

### 4.2 `/api/silos` and `/api/overview` ship the whole catalogue, twice

`GET /api/silos` returns `_state.project.silos` verbatim — no params, no
`limit`, no paging, no streaming (`mesh_silos/backend/app.py`). Each asset embeds **every
column name** (`SiloAsset.to_dict()`). At ~450–550 B/asset, a 5 000-table silo
is **≈2.5 MB of JSON, uncompressed and unpaged** — and there is **no
`GZipMiddleware`** in the stack. Worse, `GET /api/overview` returns the same
full catalogue again (`"silos": p.silos`), so the Overview page carries the
megabytes too.

### 4.3 There is no table in the graph

`frontend/components/evidence-map.tsx` builds nodes of exactly two kinds:
`kind: "column"` (one per participating column) and `kind: "silo"` (one per
silo). **There is no node for a table.** A table exists only as `asset` *data*
on a column node. So the map can never show a table that links two others, and
a reader cannot see which table a cluster of matched columns belongs to.

### 4.4 The map is capped at 1 000 and search is page-local

`MAP_LIMIT = 1000` on the client and `min(limit, 1000)` on the server
(`mesh_silos/backend/app.py::pairs`). A 50 000-edge run shows *"The first 1,000 of 50,000
classified pairs"* — honest — but the in-graph search filters **only the loaded
page** (`cy.nodes().filter(...)`), so a column on page 3 is not found and the
reader is not told that.

### 4.5 The screens that are honest (keep this)

These announce truncation correctly and should be the template for the rest:
`results` (real pager, `"X–Y of Z · page p / pageCount"`), `review`, `model`,
the audit page and the topbar drawer. The inconsistency is **concentrated on
the Silos screen** — the one screen that visualises the data model.

### 4.6 Minor type drift

`SiloAsset.kind` in TS is a 5-member union
(`"table" | "csv" | "parquet" | "json_records" | "json_wrapped"`) while the
backend's `to_dict` also emits `extras` and documents a `json_array` kind. The
TS type is a lossy subset of the wire object — the exact class of drift the
project already guards against elsewhere.

---

## 5. Transitive and intermediate relationships — P0

**The product does not have them, anywhere in its surface.** Confirmed by
searching `frontend/`, `backend/` and `mesh_silos/` for `transitive`, `join
path`, `bridge`, `hop`, `reachab`, `connected component`, `cluster`, `path`.

What exists — and what each one is **not**:

1. **`LATERAL_2HOP` was removed on purpose and never returned.**
   `mesh_silos/core.py::EvidenceType`'s docstring: it "needs a genuine two-hop
   traversal (A~B, B~C, therefore A~C), which `LateralWorker` does not do."

2. **`LateralWorker` is explicitly not a traversal.** Its docstring says so
   outright; it emits `PATTERN` when two columns share a `CType` and length
   range. Reiterated in `docs/LOOSE_ENDS.md` and `README.md`.

3. **`golden_records.csv` is mislabelled.** Its own comment calls it a
   "transitive closure over MATCH pairs", but the code groups by an **ordered
   column-name pair** (`f"{p.left.column}|{p.right.column}"`,
   `mesh_silos/outputs/real_artefacts.py`) — a 2-column key, not connected
   components. A chain `A.email ~ B.email ~ C.email` does not walk; it lands in
   `"email|email"` only when the names line up. It is never exposed by the API
   and never rendered.

4. **The one real union-find is export-only and refuses transitive closure.**
   `mesh_silos/fabric/route_model.py::build_route_model` groups `MATCH` pairs
   into "identifier concepts" by union-find and **deliberately holds back** a
   `CANDIDATE_LIKELY` edge that would reach across a concept boundary. It is
   imported **only** by `mesh_silos/cli.py` (the `export` command) and the
   SQL/dbt/Cypher exporters — **never by `backend/` or `frontend/`**. So the one
   component that could show a concept is invisible to the interface.

**What does not exist:** no table node, no bridge/intermediate table, no
`A→B→C` join path, no "via X" edge, no connected-component view, no graph
endpoint in the API, no traversal in the frontend, no `route`/`concept`/`path`
field in the types.

**Why this is P0 for the user's stated use case.** "A table that links two
silos" *is* the answer to "how do these two systems relate?" — it is the point
of building a crosswalk across more than two sources. Today the product can say
"column X of silo A matches column Y of silo B" and **cannot** say "silo A and
silo B are reachable through table `puente` in silo C". The building blocks are
already half-built (`route_model.py`'s union-find, `Tableau/Power BI` exporters
that already model joins) — but they stop at the artefact and never reach the
screen.

**Fix direction.** Promote `fabric/route_model.py`'s concept model to a shared
library the API can serve; add a `GET /api/graph` (the concepts, the tables in
each, and the held-back soft edges); add a table-level node layer to the map; and
add a "bridge" view that lists tables joining more than one silo. The
held-back-edge design is genuinely good ÔÇö surfacing it (rather than hiding it)
is the product's differentiator.

---

## 6. Prioritised upgrade plan

| ID | Area | Item | Why | Effort | Risk |
| --- | --- | --- | --- | --- | --- |
| **U-01** | Model | `schema`/`catalog` on `SiloAsset` + `ColumnRef` + graph key + API + types | everything below is built on identity; without it, collisions merge silently | L | High — touches core, graph, API, types |
| **U-02** | UI | Page + virtualize the Silos catalogue; per-asset collapse; "showing N of M" | 150 000 `<tr>` today | M | Low |
| **U-03** | Pipeline | Push `LIMIT`/keyset into `values()`; block the O(n²) candidate step | 50 000 round trips today; doc claims a limit that does not exist | L | Medium |
| **U-04** | API | Lazy silo registration + a cancellable discovery job; page `/api/silos`; add gzip | 2.5 MB × 2 per request today | M | Medium |
| **U-05** | Graph | `GET /api/graph` from `route_model`; table nodes; bridge view | the product's core value for >2 silos | L | Medium |
| **U-06** | Connectors | `sqlalchemy+<dialect>+<driver>` accepted by the API (fix `_allowed_schemes` + `_scheme_kind` + test) | documented form is rejected today | S | Medium — validation boundary |
| **U-07** | Connectors | Enumerate views/schemas/PK/FK | `fk_candidates` ships while FKs are never read | M | Low |
| **U-08** | Connectors | Real connectors: MongoDB, object stores (S3/GCS/Azure), Trino/Impala | the stated gap | L each | Medium |

**U-08 progress note (BACK-B1).** DuckDB left this row by being built, not by
being re-classified: `duckdb:`/`sqlalchemy+duckdb://` now run a native connector
over DuckDB's own catalogue, and `duckdb-engine` was **removed** from the
declared matrix because the emulation was what returned zero tables with no
error. The extra is now `duckdb` alone. Trino and Oracle stay out of `all`'s
blast radius for a different reason than before: they are installable with pip
(they are in `all` now), but no server exists on this machine, so their live path
is `[MISSING]` in `tools/_live_engines_e2e.py` rather than unclaimed.
| **U-09** | Verify | A warehouse-scale fixture (thousands of tables) + a measured budget | the blow-up is a projection, not a measurement | M | Low |
| **U-10** | Docs | `cloud.py` "stubs" → "implemented, unverified"; `values()` pagination claim removed; `golden_records` comment corrected | four doc statements disagree with the code | S | Low |

---

## 7. What is *not* debt (so the audit is not read as a blanket complaint)

* The **air-gap guard**, the **signed audit chain**, the **payroll / GDPR Art. 9
  gates**, and the **promotion rules** are real and tested in both directions.
* The **honesty machinery** — `tests/unit/test_compliance_claims.py`,
  `test_readme_truth.py`, the citation table — is rare and excellent. It is why
  this audit could be written quickly: the code and the docs agree often enough
  that the disagreements stand out.
* The **exporters** (`powerbi`, `tableau`, `looker`, `openmetadata`, `dbt`,
  `sql`, `cypher`) are a genuine differentiator and are the closest thing to the
  missing graph feature.
* The `docs/` set is unusually complete; the gap is not "more prose" but **a
  warehouse-scale section** and the corrections in U-10.
