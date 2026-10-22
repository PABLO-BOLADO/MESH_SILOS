# MESH_SILOS 0.8.64 — tables, not only columns, now connect the silos

Released: 2026-10-15 · EUPL-1.2 · <https://github.com/PABLO-BOLADO/MESH_SILOS>

**Closing release for the deep upgrade audit.** `docs/UPGRADE_AUDIT.md` listed ten
items; all ten are done. The verdict at the top of that document was the theme for
all of them:

> MESH_SILOS is a **6-silo demo with a warehouse's ambition**.

Every change below is about that gap. Nothing in this release is a new feature for
its own sake: each one answers a question a real operator with a real warehouse
asks and the product could not answer.

---

## 1. The table-level relationship graph

The product could say which *columns* look alike. It could not say which *tables*
join which systems, and it could not answer the question a steward actually asks
of a run over more than two sources:

> **Is there a table standing between two silos?**

Such a table is a **bridge** — it holds a key from one silo and a key from
another. It is how two systems that share no column at all turn out to be
joinable, and before this release it was invisible: the grouping existed inside
`fabric/route_model.py`, where no screen or endpoint could reach it, and nothing
anywhere turned columns into *tables*.

`mesh_silos/matching/relationship_graph.py` is that missing layer.

* A **node** is a table, `silo[.schema].asset`. The graph keys on the
  `(silo, schema, asset)` tuple and never on the rendered string, because an asset
  name may itself contain a dot (`crm_export.csv`) and re-parsing the display form
  would put the extension in the schema and fuse two different files.
* An **edge** is an identifier concept shared between two tables, so a reader can
  always get from a table-level link back to the exact columns and their evidence.
* A **bridge** is a table reaching two or more silos *other than its own* —
  counted on the edges, so the rule is checkable rather than asserted.

It is built through the same `build_route_model` the SQL/dbt/Cypher exporters use,
so a screen and an artefact cannot disagree about what the crosswalk says. Weak
pairs that would merge two strong concepts stay held back and are *reported*, never
joined.

**Where to see it:** `GET /api/graph`, the **Tables & bridges** section on the
Model screen, and the new **Columns / Tables** switch on the Map screen — where a
bridge is coloured apart at fit-to-view zoom and selecting a table reports the
silos it reaches by name, so the claim can be checked instead of trusted.

**No fixture fallback, deliberately.** Every other read falls back to demo data so
a screen renders with the backend down. A graph does not: its whole value is the
claim "these specific tables link these specific silos", so an unreachable backend
resolves to *no data* and says so. A bridge table that does not exist is worse
than an empty panel.

---

## 2. Declared primary and foreign keys

`fk_candidates.csv` listed pairs the *profiler* believed might be a foreign key.
That is a hypothesis, and it was all the product had — while the database sitting
next to the profiler had the constraints written down in its own catalogue.

The connector now reads them (`get_pk_constraint`, `get_foreign_keys`), and they
travel through `SiloAsset`, `to_dict`, `/api/silos`, `silo add` and the Silos
screen, which marks `PK …` and the declared-FK count on each asset.

The field that matters most is `has_declared_keys`. An empty key list is
ambiguous — a CSV has no constraints to read, a relational table may simply have
none — and reporting them the same way would be a finding the connector never
made. So "was asked" is recorded separately from "declared nothing".

And they are **consumed**, which was the audit's actual complaint:

* `weave` writes `declared_keys.csv` plus a `declared_keys.json` sidecar, because
  a foreign key is a property of the source catalogue and cannot be recovered from
  the pairs afterwards.
* `export` marks **every row** of `fk_candidates.csv`: `declared` where the source
  states that exact key, `inferred` otherwise. A declared row can be deployed; an
  inferred row needs a human — and the file now says which is which.
* A **cross-silo** pair is never `declared`, whatever it scores. A foreign key
  names a table in its own database.
* Only *foreign* keys label anything; a primary key relates nothing.

---

## 3. The database matrix, and errors that name the fix

`sqlalchemy+sqlite:///…`, `+postgresql+psycopg://…`, `+mysql+pymysql://…`,
`+trino://…`, `+duckdb:///…` — one connector covers them all, plus Redshift,
CockroachDB, MariaDB, MemSQL and TiDB through the wire protocol they speak.

What was missing was a *statement* of that, and a usable error when the
installation is incomplete. A dialect needs **two** separate packages, and the raw
failures name neither:

```
NoSuchModuleError: Can't load plugin: sqlalchemy.dialects:trino
ModuleNotFoundError: No module named 'pyodbc'
```

Both are now rewritten into a sentence naming the package, the `mesh-silos[…]`
extra that installs it, and the fact that the connector itself is fine:

> The 'trino' dialect is not installed as a SQLAlchemy plugin. Install the dialect
> with `uv pip install sqlalchemy-trino` or `uv pip install "mesh-silos[trino]"`.
> It also needs a database driver; install any of trino. trino also reaches
> presto, which speak the same protocol.

The translation is deliberately **narrow**: only those two "something is not
installed" failures are touched. A malformed URL or an unreachable host keeps its
own error, because rewriting an error you do not understand into an error you do
is how a message becomes a lie — and there is a test asserting that an unreachable
Postgres host does *not* produce an install hint.

`GET /healthz/deep` now reports `sql_dialects`: what is usable on *this*
installation, checked without importing anything.

---

## 4. Performance: the warehouse

Three changes, all measured rather than argued.

**Row counts are deferred.** `POST /api/silos` used to take one
`SELECT COUNT(*)` per table — a full scan each — so registering a warehouse-scale
source left the operator watching a spinner for minutes, doing work no caller had
asked for. Above 200 tables the counts are not taken: `row_count` stays `-1`,
`extras.row_count_deferred` marks every asset so "we chose not to count" can never
be read as "the table is empty", and `count_rows()` fetches one on demand. Below
the threshold nothing changed at all.

**The candidate generator at table scale.** `DistributionWorker.candidates` walked
every pair of columns in the silo applying two predicates that are properties of a
*single* column. On a 1,200-table fixture it spent **16.6 s of a 21.6 s weave** and
made **46 million** `CType` lookups on columns it had already decided to skip,
because on a warehouse most columns are empty. Hoisting the guard is sound — the
old loop applied exactly those predicates before yielding, so the pair set is
identical — and the per-1,000-column cost went from *rising* (1036 → 1411 ms, i.e.
tending quadratic) to **flat** (348 → 261 ms).

`IdentifierWorker` and `LateralWorker` likewise group by CType instead of proposing
every pair and discarding inside `evidence`, keeping the exact emission order, so
`weave.json` and every artefact are unchanged.

**The fixture that found all this.** `mesh_silos/fixtures/warehouse/` builds a
wide, shallow warehouse — thousands of small tables across two silos, with a
linked minority so the graph is not empty — and
`tools/_measure_weave_budget.py --tables N` measures **and gates** on it, exiting
non-zero on its own ceilings.

---

## 5. Bugs fixed

**`sqlalchemy+sqlite:///…` could not be registered through the API at all.**
`_validate_uri`'s `dsn` branch returned the rewritten *inner* DSN as the remainder
while `register_silo` re-prefixes the full scheme it was handed, so

```
sqlalchemy+sqlite:///C:/data/x.db     →     sqlalchemy+sqlite:sqlite:///C:/data/x.db
```

and the endpoint answered *"Could not parse SQLAlchemy URL from given URL string"*.
The same for DuckDB and for any dialect whose database is a local file. It worked
from the CLI, which never calls that function — and it was *introduced by the path
rewrite that checks the database against the data root*, which is the check that
stops a silo being opened from outside the operator's declared directories.

**An empty table was reported as "row count unavailable".** The expression
`int(... .scalar() or -1)` maps a legitimate `0` to `-1` because `0` is falsy.
`COUNT(*)` always returns exactly one row, so `None` from `scalar()` means the
query did not run — and only that is unknown.

---

## 6. What this release does **not** do

* **No object stores, Elasticsearch, or the SaaS/REST family.** Each needs a
  client library and a live endpoint, so none can be built *and verified* here.
  Writing untested connector code is precisely what this release removed
  elsewhere, so they are absent rather than stubbed — and deliberately not listed
  as "implemented, not verified" either.
* **No `impala://`.** It has no SQLAlchemy dialect whose distribution could be
  verified on this machine, and guessing a plugin name is how an error message
  becomes a wrong instruction.
* **`DistributionWorker`'s pair loop is still not indexed.** It cannot be, safely:
  its gate is `score = 1 - (jsd + ljsd)/2 >= 0.5`, so disjoint value supports still
  produce evidence when the length buckets agree. The index that was written for it
  silently emptied a fixture's graph, and the counter-example is now recorded in
  the code so it is not written again.

---

## Upgrading

Nothing to migrate. Two things to know:

* `POST /api/silos` no longer returns row counts for a silo with more than 200
  tables. The payload says so per asset; `SELECT COUNT(*)` was decoration, not an
  input to any decision.
* `fk_candidates.csv` gains a `declared` column when the run carries declared keys.
  A run whose silos are files, or one woven before this version, reproduces the
  previous output exactly.

## Verification

```
python tools/_scan_secrets.py
python -m ruff check .
uvx bandit -c .bandit -r backend mesh_silos -q -ll
python tools/_smoke_ui.py
python tools/ci.py frontend
python tools/_verify_csp.py
python scripts/build_ui.py --check
python tools/_measure_weave_budget.py --rows 10000
python tools/_measure_weave_budget.py --tables 300
pytest tests
```

All pass. `pytest tests` collects 1,662 tests: 1,640 passed, 20 skipped,
2 xfailed.
