# MESH_SILOS — User Guide

For the person who has to answer *"why did you decide these two columns are the
same customer?"* in front of an auditor.

This guide is written against **0.8.60**. It replaced a "Sprint 1" stub that had
been describing a 0.8.37 build for sixteen releases, which is the kind of drift
`docs/ANTI_SLOP.md` rule 1 exists to prevent — and which that stub was breaking.

- *What it does and does not do* → this page
- *Deploying and diagnosing it* → [`RUNBOOK.md`](RUNBOOK.md)
- *How it is built* → [`ARCHITECTURE.md`](ARCHITECTURE.md)
- *Why it is safe to run near real data* → [`../SECURITY.md`](../SECURITY.md)
- *The engine that is carried inside it* → [`ENGINE.md`](ENGINE.md)
- *What is planned and what is known-broken* → [`ROADMAP.md`](ROADMAP.md), [`LOOSE_ENDS.md`](LOOSE_ENDS.md)

---

## In one paragraph

MESH_SILOS reads your data silos **in place** — files and database connections, never
a copy — works out which columns across them mean the same thing, and writes
the mapping down as artefacts: a crosswalk, an evidence graph, SQL for a
federated view, and models for the BI tools you already use. It decides by what
the **values are**, not by what the column is called, and it keeps the evidence
for every decision so the decision can be defended. It runs offline. It never
writes to your data.

## In one command

```bash
make verify
```

That builds the synthetic bank fixture (six silos, every connector type: SQLite,
CSV, JSON, Parquet), runs the orchestrator, writes the artefacts into `out/`,
and verifies the chain of custody. If you are on Windows and have no `make`:

```powershell
.venv\Scripts\python.exe -m mesh_silos verify
```

## The five things you will actually do

### 1. Point it at your data

```bash
mesh_silos init                     # creates the project (mesh_silos.json)
mesh_silos silo add csv:D:/data/clientes.csv
mesh_silos silo add sqlite:D:/data/crm.sqlite
mesh_silos inspect sqlite:D:/data/crm.sqlite   # see assets + signatures first
```

A URI is `<scheme>:<target>`. The scheme picks the connector:

| Scheme | For |
| --- | --- |
| `csv` `tsv` `json` `jsonl` `ndjson` `parquet` `xlsx` | files on this machine |
| `sqlite` | a `.sqlite` / `.db` file |
| `duckdb` | a DuckDB database file. Reads DuckDB's own catalogue, and takes no extra dependency: `duckdb:/D:/data/analitica.duckdb` |
| `sqlalchemy+postgresql` `sqlalchemy+mysql` `sqlalchemy+mssql` `sqlalchemy+oracle` | a database server. Any `sqlalchemy+<dialect>[+<driver>]` works as long as the dialect's DBAPI driver is installed — e.g. `sqlalchemy+trino://`, `sqlalchemy+duckdb:///x.db` |
| `mongodb` (`mongo`) | a MongoDB server. A collection is the asset; nested documents contribute dotted columns (`address.city`). Needs `pip install 'mesh-silos[mongo]'` |
| `snowflake` `bigquery` `databricks` | a warehouse (see the caveat below) |

**If a table cannot be read, the run says so.** The catalogue carries
`unreadable` and `unreadable_count` for every silo, so `12 tables` is never
ambiguous between *"there are 12"* and *"there are 13 and one would not open"*.
`GET /api/silos/{name}/assets` prints the reason for each one.

Local paths must sit inside `$MESH_DATA_ROOT` (or `$MESH_DATA_ROOTS`,
`pathsep`-separated). That is a boundary, not a suggestion: a URI naming a file
outside it is refused with `MESH_E001`, and so is a local path smuggled into a
warehouse DSN's query string. `docs/RUNBOOK.md` has the full table.

### 2. Run the orchestrator

```bash
mesh_silos weave
```

Silos are profiled by **content signature** — format, entropy, length
distribution, value patterns — and then compared. Each comparison produces
evidence, and the evidence is what promotes a pair:

| Verdict | Meaning |
| --- | --- |
| `MATCH` | The values overlap and the evidence corroborates it. |
| `CANDIDATE_LIKELY` | Strong but not conclusive → goes to human review. |
| `REDUCED` | Matches, but touches special-category data (GDPR Art. 9) → deliberately degraded, cannot reach an artefact. |
| `EXCLUDED` | Matches, but is a column that must never be joined (payroll, health). |
| `NO` | Compared, no evidence. The majority, and correctly so. |

**If a pair cannot be justified by its evidence, it is not promoted.** A false
negative costs you a review; a silent false positive costs you an audit finding.

### 3. Read the artefacts

```bash
mesh_silos export --emit all
```

Writes into `out/`:

| Artefact | For |
| --- | --- |
| `id_crosswalk.csv` / `.parquet` | one row per unified identity, with the evidence and the **direction** (`1:1` / `1:X` / `X:1` / `X:X`) |
| `golden_records.csv` | the surviving values chosen per entity |
| `fk_candidates.csv` | column pairs that look like a foreign key |
| `temporal_windows.csv` | when each source's data is valid |
| `validation_rules.yaml` | the assumptions as machine-checkable rules |
| `federated_<dialect>.sql` | a view per identifier concept (`sqlite`, `postgresql`, `duckdb`) |
| `dbt/` | a dbt project: sources, staging, `{{ ref() }}` models, crosswalk as tests |
| `neo4j.cypher` | a node per column, a `[:SAME_ENTITY]` edge per promoted pair |
| `map.html` | the evidence graph, self-contained — opens with no server |
| `executive_summary.html` | the one-page read-out |
| `compliance_readiness.html` | the self-assessment (see §5) |
| `artefacts.sha256` | the chain-of-custody manifest over all of the above |

The BI-tool models (`powerbi`, `tableau`, `looker`, `openmetadata`,
`great_expectations`, `soda`) come from the same registry — see the table in the
[README](../README.md#from-crosswalk-to-bi-tools).

### 3b. Set the match direction on the Model screen

Each promoted pair is a *relationship*, and the **Model** screen (in the
Operations layer) lists them the way a Power BI model tab does: the two columns,
the verdict, and the cardinality between them. The cardinality is inferred from
how many distinct values the profiler saw in each column — `1:1` both unique,
`1:X` left unique, `X:1` right unique, `X:X` both repeat — and `?` when the
profiler saw no rows to measure.

A small sample can read as unique when the full column repeats, so you can set
the direction by hand. That is a governed act, not a preference: it is recorded
in the signed audit log with your identity (roles `steward` / `reviewer`), and
the screen shows `inferred` or `manual` next to each value so a measurement is
never mistaken for a judgement.

### 4. Answer the auditor

Every decision is on a **signed, hash-chained log**. Each entry carries its own
custody:

- `signed` — reached the Ed25519-signed, hash-chained file on disk.
- `memory` — an operational event that only ever lived in the API's read mirror.

The chain verifies against a **public key you hold**, and the interface says
which of three states it is in rather than showing a green tick: *valid and
anchored* (a key you hold signed it), *consistent but unanchored*
(tamper-**evident**: whoever can write the file can re-sign it), or *not
verified*. A control that cannot report failure is not a control.

### 5. Know what the compliance screen is not

`mesh_silos` generates DPIA, DPA, EU AI Act Annex IV and ENS-media material.
It also **marks itself**, and it publishes the score **with the seven controls it
summed**, so the number can be checked by arithmetic rather than taken on trust:
`controls`, `controls_present`, `controls_total` and `out_dir_present` are in the
same payload as the score. The score is a heuristic (`0.5 + 0.07 × present`), not
a certification, and "material gaps; do not claim certification" is written next
to three of the four frameworks.

It is **designed for** the RGPD, LOPDGDD, EU AI Act and ENS-media. It is **not
certified** against any of them, and the generated documents say so in the
document itself.

---

## Running the interface

```bash
python -m mesh_silos            # launcher: starts the server, opens a browser
uvicorn mesh_silos.serve:app    # container shape: fixed host/port, UI at /
```

Both mount the same prebuilt UI at `/` and the API under `/api`. On first run
the launcher seeds an admin from `$MESH_BOOTSTRAP_USER` /
`$MESH_BOOTSTRAP_PASSWORD` and writes the generated password to
`bootstrap-credentials.txt` beside `auth.sqlite`, with an owner-only ACL.

Five roles, and the separation is enforced rather than decorative — an
`engineer` builds candidate pairs and **cannot** grade them; a `reviewer` (or
`steward`) decides. The full matrix is `mesh_silos/backend/auth.py::ROLE_MATRIX`.

> **If the interface loads and sits on "Checking your session…" forever**, the
> Content-Security-Policy does not cover the UI that is being served. Run
> `python scripts/build_ui.py --stage-only`. Since 0.8.59 the launcher prints
> this as an `ERROR` with that exact command instead of failing silently.

---

## Verifying it yourself, at each layer

Nothing below needs the network.

| Command | What it proves |
| --- | --- |
| `mesh_silos check-air-gap` | the process refuses an outbound call |
| `mesh_silos verify` | fixtures → weave → export → map, end to end |
| `pytest tests -q` | the Python suite (2365 tests collected) |
| `python tools/_audit_stubs.py` | no dead-end function, phantom export or fill-me-in constant (also run by the suite) |
| `ruff check .` | the lint policy |
| `bandit -c .bandit -r mesh_silos -q -ll` | no medium+ static-analysis finding |
| `python tools/_scan_secrets.py` | no credential-shaped text in the tree |
| `pip-audit --strict` | no known CVE in the installed dependency set |
| `python tools/_smoke_ui.py` | a real browser renders every route, it hydrates, no clock says 1970 |
| `python tools/_browser_journeys.py` | five **signed-in** journeys in a real browser: sign in, `/map` by keyboard, `/intake` YAML written to disk and read back byte for byte, a decision on `/review`, and the `/artifacts` envelope. Exits 3 = SKIP when there is no browser |
| `pytest tests/unit/test_smoke_ui_render.py` | the smoke tool decodes the DOM as UTF-8 with a stated codec, so a Windows console's code page cannot turn a decode error into a phantom "no DOM" (it did `[M]`) |
| `python tools/ci.py frontend` | lint + typecheck + build + the two frontend harnesses |

`mesh_silos uninstall` removes what MESH_SILOS created — artefacts, secrets, the
audit log — and reports a count of anything left behind. `--dry-run` lists
without deleting.

### Putting it back

`uninstall` is only safe if there is a way back, so there is one:

| Command | What it does |
| --- | --- |
| `mesh_silos backup <dir>` | archives the state that **cannot** be regenerated: `mesh_silos.json`, the weave, the profile cache, the pair-direction decisions, `.silos/` (credentials, users, the API's chain) and the signed audit chain. `--list` prints what would travel and what would not, with a reason for every row, and writes nothing. |
| `mesh_silos restore <dir> --yes` | puts it back. `--dry-run` prints the plan; without `--yes` it writes nothing; if a destination file already exists it also needs `--overwrite`, because "put it back" and "replace what is here now" are different instructions. |

Three things it deliberately will not do, and they are the point:

- the archive never contains the **at-rest key** — an archive holding both the
  ciphertext and its key is not encrypted. The manifest records the key's
  fingerprint instead, and a restore under a different key is refused (or you
  pass `--skip-cache` and let the next weave re-profile);
- it never archives **your source data** (`data/`) or the model weights;
- it never **replaces a chain of custody**. Two audit chains cannot be merged,
  so an archive's chain is written only onto a host that has none; otherwise it
  is kept and the restore is appended to the chain already there.

---

## What it does not do

Stated because a governance tool that overstates itself is worse than one that
does less.

1. **It does not encrypt your data at rest.** That is the volume's job, and the
   generated compliance documents say so. One store is the exception, and it is
   the exception because it is the product's own: the **profile cache** holds
   verbatim column values, so it is encrypted with AES-256-GCM and a key from
   `$MESH_AT_REST_KEY` (or generated once and restricted on disk).
   `/healthz/deep` reports the state it is actually in.
2. **The cloud connectors (Snowflake, BigQuery, Databricks) have never been run
   against a real warehouse.** They are written and covered by tests with fake
   cursors; the real read is unverified.
3. **The BI-tool files have not been opened in their tools.** They are generated
   and parsed back in tests; no Power BI Desktop / Tableau / Looker confirmed
   they load without complaint.
4. **`translation_tables/` comes out empty from the CLI.** The writer works and
   the directory is listed under `produced_groups`, so `/api/artifacts` reports
   it as **declared but not produced** rather than counting an explanation as a
   table. The CLI does not pass a value provider, and wiring one from the
   profiled value sets would ship NIFs, e-mails and IBANs — 19 identifier
   concepts on the bundled bank. Deliberate, with the number in
   `docs/LOOSE_ENDS.md`.
5. **The SLM is a 1.7 B model.** It arbitrates ambiguous cases only when
   algorithmic evidence corroborates it, and it makes mistakes.
6. **The network guard is at the Python level, not the kernel.** A native binary
   could bypass it. It covers the use case; it is not a cage.
7. **It is not certified** against any framework, and does not claim to be.

`docs/LOOSE_ENDS.md` is the complete, maintained list.
