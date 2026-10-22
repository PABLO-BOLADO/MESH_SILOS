# MESH_SILOS

**Map your reporting silos into a single crosswalk — without moving the data, and without a network connection.**

MESH_SILOS is a local-first data-governance tool for organisations whose
reporting data is scattered across banks, insurers, CRM exports and
legacy databases. It reads those sources **read-only**, works out which
columns describe the same real-world entity, and produces a defensible
crosswalk with the evidence behind every decision.

Built for the question a data steward has to answer in front of a
compliance officer:

> *"Why did you decide these two columns are the same customer?"*

The answer is a file, not a hunch.

---

## Why this exists

Consolidating reporting across silos is normally solved by copying the
data into a warehouse. That creates a new copy of the most sensitive
data you own, in a system nobody audited — exactly what the GDPR and
the EU AI Act ask you not to do.

MESH_SILOS takes the opposite approach: it never moves the data. It reads
the schemas, profiles the columns, compares them, and emits a
**crosswalk** — a mapping artefact, not a copy. The silos stay where
they are, under their existing access controls, and the only new
artefact is the mapping itself.

It runs air-gapped. The tool installs a socket guard at import time and
refuses outbound connections and name resolution through the six entry
points it patches: `create_connection`, `socket.connect`,
`socket.connect_ex`, `getaddrinfo`, `sendto` and `sendmsg`. Four legacy
resolvers are **not** patched — `socket.gethostbyname`,
`socket.gethostbyname_ex`, `socket.gethostbyaddr` and
`socket.getnameinfo` — so the guard is a gate on the paths libraries
actually use, not a kernel boundary. `mesh_silos/security/air_gap.py`
names them in `UNGUARDED_ENTRY_POINTS`, and `GET /air-gap` and the
`status()` they publish report them next to the patched map, so the
report never reads as more than the tool can defend. On a host where the
difference matters, the interface has to be down; see
[`SECURITY.md`](SECURITY.md).

---

## Documentation

Every document below is linked from here, which is not decoration: five of them
were written, committed and then linked from nowhere, so nothing pointed a
reader at them and nothing noticed when they went stale. That is now a gate
rather than a promise — `tools/_verify_doc_index.py` fails if any document under
`docs/` is reachable from nowhere, or if any document links to a file that does
not exist.

| Read this | For |
| --- | --- |
| [`docs/RELEASED.md`](docs/RELEASED.md) | **Start here.** What this version is, the three numbers that describe it, and what it does not claim |
| [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md) | Doing the work: point it at data, run the weave, read the artefacts, answer the auditor |
| [`docs/RUNBOOK.md`](docs/RUNBOOK.md) | Deploying it, the full environment-variable table, diagnosing it when it breaks |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | How it is built: connectors, evidence graph, workers, promotion rules |
| [`SECURITY.md`](SECURITY.md) | The security **policy**: the air-gap vectors and the four it does not patch, the data-root boundary, read-only layers, encryption at rest, backup and restore, the automated gates, and how to report a vulnerability |
| [`docs/ENGINE.md`](docs/ENGINE.md) | The SLM that is carried inside the program on every platform |
| [`docs/PERFORMANCE.md`](docs/PERFORMANCE.md) | Measured throughput, and the machine those numbers came from |
| [`docs/ROADMAP.md`](docs/ROADMAP.md) | What is next, ordered by what breaks the product, with a check named for each item |
| [`docs/LOOSE_ENDS.md`](docs/LOOSE_ENDS.md) | The maintained list of everything knowingly not done |
| [`docs/UPGRADE_AUDIT.md`](docs/UPGRADE_AUDIT.md) | The debt audit: what is still green, measured — data model, connectors, scale, interface — with a prioritised plan |
| [`docs/FAQ.md`](docs/FAQ.md) | The questions that keep coming back |
| [`docs/DESIGN.md`](docs/DESIGN.md) | Why the interface and the artefacts look the way they do |
| [`docs/FINE_TUNE.md`](docs/FINE_TUNE.md) | The QLoRA path for the optional local model |
| [`docs/ANTI_SLOP.md`](docs/ANTI_SLOP.md) | The rules a PR has to satisfy, including "a user-visible defect gets a check at the layer that can see it" |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Getting a checkout running and getting a change accepted |
| [`CHANGELOG.md`](CHANGELOG.md) | What changed, release by release |
| [`RELEASE_NOTES_0.8.68.md`](RELEASE_NOTES_0.8.68.md) | What this version closes, what it does not, and how to check it |

### Audits, and the records of what was closed

| Read this | For |
| --- | --- |
| [`docs/PRODUCT_AUDIT.md`](docs/PRODUCT_AUDIT.md) | The scored audit of `0.8.67` — eight weighted criteria, 85/100 — with a dated `0.8.68` revision note that inventories what moved instead of re-scoring |
| [`docs/BACKEND_AUDIT.md`](docs/BACKEND_AUDIT.md) | Ten backend surfaces, a reproduction per claim, and the table of what was **not** looked at |
| [`docs/APPLIANCE_AUDIT.md`](docs/APPLIANCE_AUDIT.md) | The appliance deployment: one binary, a local UI, no inbound path |
| [`docs/UI_UX_AUDIT.md`](docs/UI_UX_AUDIT.md) | The interface audit that produced the current screens |
| [`docs/UI_DESIGN.md`](docs/UI_DESIGN.md) | The design intent behind them |
| [`docs/SECURITY.md`](docs/SECURITY.md) | The security **threat model**: what an attacker gets, why there is no OIDC, and how `MESH_EGRESS_ALLOW` decides which databases are in bounds |
| [`docs/IMPROVEMENT_PLAN.md`](docs/IMPROVEMENT_PLAN.md) | The measured performance and scale plan, including what it declined |
| [`docs/CLOSURE_BACK.md`](docs/CLOSURE_BACK.md) | The backend band's acta: every goal, its gate list, and what it left open |
| [`docs/CLOSURE_FRONT.md`](docs/CLOSURE_FRONT.md) | The same, from the front band |

`docs/VERIFICATION_PLAN.md` and `docs/AUDIT.md` are the verification design and
the audit record. [`docs/MASTER_PROMPT.md`](docs/MASTER_PROMPT.md) and
[`docs/MASTER_PROMPT_PRODUCTION.md`](docs/MASTER_PROMPT_PRODUCTION.md) are the
original requirements, and
[`docs/GOAL_PROMPT_FINAL.md`](docs/GOAL_PROMPT_FINAL.md),
[`docs/CONVERSATION_LOG.md`](docs/CONVERSATION_LOG.md) and
[`docs/ITINERARY.md`](docs/ITINERARY.md) are the project's own working history.
They are kept because the record is worth having, and they are **not** a
description of the current build — the code is.

---

## What it produces

| Artefact | What it is |
| --- | --- |
| `id_crosswalk.csv` / `.parquet` | Promoted column pairs with their score, evidence and **direction** (`1:1` / `1:X` / `X:1` / `X:X`) |
| `golden_records.csv` | The reviewable subset — what a human signed off |
| `fk_candidates.csv` | Foreign-key candidates, scored |
| `validation_rules.yaml` | Reusable rules extracted from the run |
| `temporal_windows.csv` | Time-bounded matches |
| `map.html` | A self-contained interactive evidence map (no server) |
| `weave.json` | The full evidence graph — every pair, not only the promoted ones |
| `audit.jsonl` | Hash-chained, Ed25519-signed decision trail |
| `compliance/` | DPIA, DPA, EU AI Act Annex IV, ENS readiness |
| `compliance_readiness.html` | RGPD / LOPDGDD / EU AI Act / ENS scores |
| `executive_summary.html` | One-page summary for a non-technical reader |
| `artefacts.sha256` | Checksums of everything above |
| `translation_tables/` | Per-concept code mappings (`canonical,silo,observed`). The directory is always created and carries a `README.txt` explaining itself; it is **populated only when a value provider is supplied**, which no shipped command does — see *From crosswalk to BI tools* below. `GET /api/artifacts` reports it as a missing group rather than counting the explanation as a table |

**Which command writes what.** `mesh_silos weave` produces `weave.json` and the
declared-key sidecar; `mesh_silos export` renders the rest of the table from it;
`mesh_silos verify` does both in one process for the bundled fixture. The set is
defined once, in
[`mesh_silos/outputs/artefact_set.py`](mesh_silos/outputs/artefact_set.py)
(`PRODUCED_BY_EVERY_PATH`), and
`tests/integration/test_artefact_set_parity.py` asserts it against isolated runs
of `export` and `verify` — because between v0.7.1 and v0.8.66 `export` silently
wrote ten of these and `verify` sixteen, and the six-file gap was the DPIA, the
DPA, the Annex IV, the ENS report and this manifest.

Two artefacts belong to the run rather than to the rendering, and only `verify`
writes them: `audit.jsonl` (the signed, hash-chained decision trail — append-only,
so it is written where the decisions are made) and `declared_keys.csv` (read from
the live catalogue, or from the sidecar `weave` leaves for `export`).

The Controller named in the DPA and the project name in the DPIA are settable:
`--controller`, `--processor`, `--project-name` on `export` and `verify`. Unset,
each renders an unmistakable placeholder rather than a plausible-looking name,
because a DPA that invents a Controller forges the document whose function is to
record who the parties are.

Every promotion carries the evidence that produced it. Two columns
reach `MATCH` only when values actually overlap — not because they
look alike.

### Match direction (cardinality)

A promoted pair is a *relationship*, and every relationship has a cardinality:
how many rows on one side a row on the other relates to. MESH_SILOS measures it
from the two columns' profiled **uniqueness** — if every value the profiler saw
is distinct the column is a `1`, if values repeat it is an `X` — and records the
pair as `1:1`, `1:X`, `X:1` or `X:X`. The direction is written into
`id_crosswalk.*`, `weave.json` and the API, and shown on the **Model** screen
(the relationships view, shaped like a Power BI model tab).

The inference is only as good as the profiler's sample: a column read as a
fixed-size sample can look unique when the full column repeats. So the direction
can be **overridden by hand** on the Model screen — and because that is a
governed judgement, not a preference, the override is recorded in the signed
audit chain with the reviewer's identity (`POST /api/pairs/direction`, roles
`steward` / `reviewer`). The interface labels a measured value `inferred` and a
hand-set one `manual`, so the two can never be confused.

### From crosswalk to BI tools (Power BI, Tableau, Looker…)

`id_crosswalk.*` is the mapping; BI tools need a **model** built from it. MESH_SILOS
ships eight route exporters driven by the same crosswalk, reached two ways:

```bash
# CLI: SQL / dbt / Cypher (the three with a --emit flag)
mesh_silos export --emit sql:postgresql --emit dbt --emit cypher \
                  --source-map sources.json      # {"silo": ["schema", "table"], …}
```

The other six are registered in `mesh_silos/fabric/registry.py` and are used
**programmatically** — there is no `--emit` value for them yet:

```python
from mesh_silos.fabric.registry import run_exporter, run_exporter_all
# one exporter -> out/ (returns an ExportResult; never raises on a bad exporter)
run_exporter("powerbi", pairs, out_dir)      # model.bim + TMDL + data/*.csv
run_exporter_all(pairs, out_dir)             # all six; failures are isolated
```

| Exporter | Emits | Opens in |
| --- | --- | --- |
| `sql` (CLI) | `federated_<dialect>.sql` — one view per concept | any SQL engine (sqlite/duckdb/postgresql) |
| `dbt` (CLI) | a dbt project, crosswalk as tests | dbt |
| `cypher` (CLI) | `neo4j.cypher` — a node per column, `[:SAME_ENTITY]` per pair | Neo4j |
| `powerbi` | `model.bim` (TMSL) + a TMDL folder + `Dim_*.csv` | Power BI Desktop 2024-07+ / Tabular Editor |
| `tableau` | `mesh_silos_crosswalk.twb` | Tableau Desktop 2020.4+ |
| `looker` | a LookML project (views, explores, joins) | Looker ≥ 7 |
| `openmetadata` | ingest config + Table entities | OpenMetadata ≥ 1.3 |
| `great_expectations` | expectation suites | Great Expectations 0.18 |
| `soda` | `checks.yaml` | Soda Core 3.x |

**Transition tables** (`translation_tables/`) are the value-level companion to
the crosswalk: for each promoted concept, which *observed* values in each silo
map to the same *canonical* value. They need values, which means connectors, so
they are produced through the Python API rather than the flag-only CLI:

```python
from mesh_silos.outputs.real_artefacts import write_translation_tables
from mesh_silos.connectors import open_silo

conns = {"crm": open_silo("crm_export.csv", name="crm"), "core": open_silo("customers_es.sqlite", name="core")}
write_translation_tables(promoted, out_dir,
                         fetch_values=lambda silo, asset, col: conns[silo].values(asset, col))
```

Each file is `canonical,silo,observed`.

**Why there is no `--values` flag, measured and decided.** Wiring a default
provider from the sampled values the profiler already holds costs 1.5 % of a
weave, so cost was never the objection: the writer groups **every** `MATCH` pair
with no type filter, and on the bundled bank that is 19 concepts, all of them
identifiers (NIFs, e-mails, phone numbers, IBANs). A default would put personal
data in an artefact. `export` — the documented path on real data — could not join
in either, because `weave.json` carries no values and serialising them there is
the same leak one file earlier. So the directory explains itself in a
`README.txt`, `GET /api/artifacts` reports it as a **missing group** rather than
counting the explanation as a table, and `mesh_silos verify` prints how many
earlier run directories sit beside the new one (pruning only with
`--keep-last N`, never by default).

### Compliance scores are computed, not asserted

`mesh_silos verify` derives the four framework scores from the run: how
much of the promoted set is verified against values, how much
sensitive data was caught before promotion, and whether the signed
audit chain verifies end to end.

What "verifies" is worth depends on one thing, and the report says
which of the two you are reading. With `$MESH_AUDIT_PUBLIC_KEY_HEX`
pinned to a key you hold, verification means an entry signed by
anyone else fails -- a custody claim. With it unset, the default
signing key is generated per process, so verification means only that
nobody re-signed the chain inconsistently: tamper-*evident*, not
tamper-*proof*, because whoever can write the file can re-sign it.
The generated artefacts print that distinction rather than picking
the flattering reading.

A run with no evidence scores low and says so. That is deliberate —
before v0.7.1 the report printed the same four numbers (0.92, 0.88,
0.81, 0.74) on every run regardless of the data, which made a
compliance report that could not fail.

---

## Install

```bash
pip install "mesh-silos[all] @ git+https://github.com/PABLO-BOLADO/MESH_SILOS"
```

**The distribution name is `mesh-silos`, and it is not on PyPI yet.** The
plain name `mesh_silos` belongs to an unrelated package — "Easy Automation
using Selenium", GPLv3, a different author — so installing *that* and
then running `mesh_silos` gives you a Selenium wrapper, not this tool. The
name was chosen for this project because PyPI returned 404 for it
(checked against the PyPI JSON API on 2026-10-08); `mesh_silos` is the import
name and the console script, and neither changes.

Until the package is uploaded, install from the repository as above.
When it lands, this becomes `pip install "mesh-silos[all]"` and this
paragraph goes with it.

Python 3.11+. No database server, no Docker, no cloud account.

### The desktop program (a window, not a browser tab)

Two executables are produced from one specification, because one binary cannot be
both a windowed program and a tool that can talk to a terminal:

```bash
python -m PyInstaller mesh_silos.spec --clean --noconfirm
python tools/_verify_packaged.py            # builds, starts, drives both over HTTP
```

| Binary | What it is |
| --- | --- |
| `mesh_silos.exe` | Double-click and the product opens in an **application window** — no address bar, no tabs, no browser menu. There is no terminal flashing up beside it. ~82 MB. |
| `mesh_silos-cli.exe` | The same program with a console, for a terminal, a script or a scheduled task. `mesh_silos-cli --version`, `... verify`, `... check-air-gap`. |

The windowed build has no console, so its output is teed to
`%LOCALAPPDATA%\MESH_SILOS\logs\mesh_silos.log` (`$XDG_STATE_HOME` elsewhere;
`$MESH_LOG_FILE` overrides). **Measured:** a windowed build with
`console=False` prints *nothing* to a terminal — which is why the console
counterpart exists rather than being a convenience.

The GGUF reasoner is **not** baked in by default (the one in `models/` is
996.7 MB). Set `MESH_BUNDLE_MODEL=1` for a build that carries it, or let the
operator run `mesh_silos model download` on first launch.

`$MESH_WINDOW` chooses how the UI opens: `app` (default, application window),
`browser` (a normal tab, for an operator who wants their own extensions and
history) or `off` (nothing opens — used by automated runs).

Everything above is verified by `tools/_verify_packaged.py`, which builds both
executables and then starts them, talks to `/healthz`, `/version` and `/` over
HTTP, runs the CLI, checks the log file was written, confirms the air gap is
enforced and asserts the windowed build opened an application window. Docker is
still the one path this repository cannot execute: `tools/_verify_dockerfile.py`
checks every `COPY` source, stage reference, the install ordering rule and the
`CMD` against the tree, and says so rather than implying the image was built.

**The executables are built, not shipped.** `dist/` is ignored by `.gitignore`,
nothing under it is tracked, and neither binary is attached to a release — so a
clone contains neither, and the commands above are the whole story of how they
come to exist. The deliverable a release actually stands behind is the standalone
folder below, which is rebuilt and self-tested as one of the gates. A `dist/*.exe`
older than the tree beside it is therefore a local build rather than a stale
artefact in the repository; `mesh_silos-cli --version` is what says which version
any given binary is, and it is the only thing that should be believed about it.

### Standalone folder (nothing installed on the machine)

To run MESH_SILOS where **no Python, no pip and no Docker exist**, build the
standalone folder once on a build machine:

```bash
python tools/build_standalone.py --zip
```

Add `--with-slm` to **bake the local reasoner into the folder** (engine, and
with `--slm-model <file.gguf>` the weights too), so the standalone build ships
a working SLM with nothing else installed.

That produces `dist/silos-standalone/` (and a `.zip`): a relocatable
CPython carrying every dependency the product needs, the staged UI, and
launchers. The operator unzips it and double-clicks `Start.bat`
(`./start.sh`). Nothing installs, nothing reaches the network, and the
folder can be copied to an air-gapped machine and still run.

**Measured 2026-10-11:** **183 MB** on disk; **77 MB** resident while
serving the UI. The builder's own self-test checks the version, the
air-gap, `mesh_silos verify` and `/` over HTTP inside the finished folder, so
"it works" is a result, not a claim. The heaviest member is `pyarrow`
(84 MB — Parquet is a first-class silo format); SQLAlchemy, cryptography
and `pydantic-core` follow.

What it deliberately leaves out — cloud warehouse drivers, the local-LLM
binding, the GPU training path, and OCR (which needs the external
Tesseract binary a folder cannot carry) — is *enforced*: the builder fails
if a forbidden package is present. Each missing capability degrades with
a message naming what to add.

### What a bare `pip install mesh-silos` gives you, measured

Not a promise — the exit codes and the first real message from the CLI,
run in a fresh virtualenv with nothing from this repository on the path
(`out/_audit_minimal_install.py`):

| | exit | what you see |
| --- | --- | --- |
| CLI importable and versioned | **0** | `mesh_silos 0.8.68` |
| air-gap holds | **0** | `[air-gap] OK — MESH_SILOS refused the network call.` |
| maps a local silo end to end | **0** | `[verify] promotion counts: {'NO': 335, 'MATCH': 23, 'CANDIDATE_LIKELY': 5}` |
| Snowflake silo | 1 | `snowflake-connector-python is required … Install with uv pip install snowflake-connector-python.` |
| BigQuery silo | 1 | `google-cloud-bigquery is required … Install with uv pip install google-cloud-bigquery.` |

So: **the core promise works on a bare install.** CSV, JSON, SQLite,
Parquet and Excel silos are mapped with no extra, no server and no
account. The optional capabilities do not fail silently or dump a
traceback — each one names the package it needs.

**What a bare install does not give you**, and where:

- **Warehouse silos** — Snowflake, Databricks and BigQuery need their
  driver. Named in the error above.
- **Local LLM reasoning** — `[llm]` installs the engine (a
  `py3-none-<platform>` ctypes wheel: **no compiler**), and a ~1 GB model
  is needed to reason. MESH_SILOS runs fully without it, on algorithmic evidence
  only.
- **PDF and OCR** — reached from the API intake, not the CLI. `[pdf]`
  needs `pypdf`; OCR needs `pytesseract` *and* a local Tesseract binary,
  which is why neither is in `[all]`: the Python packages install
  anywhere and the capability still would not work. A missing backend
  answers with a hint rather than empty text
  (`tests/integration/test_intake_document.py`).

From a clone, which is what most people should do anyway because it
gives you the tests and the docs:

```bash
git clone https://github.com/PABLO-BOLADO/MESH_SILOS
cd MESH_SILOS
pip install -e ".[dev]"
```

The semantic reasoner is **opt-in**. Without it MESH_SILOS runs fully, using
only algorithmic evidence:

```bash
pip install "mesh-silos[llm] @ git+https://github.com/PABLO-BOLADO/MESH_SILOS"
```

`[llm]` installs the engine **without a compiler**: `llama-cpp-python` 0.3.x
ships `py3-none-<platform>` wheels that are pure ctypes over a few MB of
shared libraries (the earlier "no Windows wheel" note was true of older
releases). The **model** is the heavy part and is a separate ~1 GB download —
or bake engine *and* weights into a self-contained build with
`python tools/build_standalone.py --with-slm --slm-model <file.gguf>`.
See [docs/ENGINE.md](docs/ENGINE.md) for how the engine is carried inside the
program and baked per platform (Windows / Linux / macOS).

Installing the extra is not what turns it on. The model stays **off**
until you ask for it:

```bash
mesh_silos weave --with-llm      # let the local SLM arbitrate ambiguous pairs
mesh_silos verify --with-llm
mesh_silos weave --no-llm        # force the rules-only path
```

`MESH_LLM_ENABLED=1` is the equivalent for unattended runs that cannot
pass a flag. `MESH_LLM_DISABLED=1` is an emergency kill-switch and
**wins** over everything else, `--with-llm` included.

The default is off on purpose. It used to be off only by accident: the
worker scanned the disk and loaded whatever GGUF it found, so the same
command gave 23 MATCH in ~3 s on a machine without the model and 143
MATCH in ~4.5 minutes on a machine with it. Whether a file happens to be
sitting on the disk is a fact about the machine, not an instruction from
the operator, and treating it as one is the bug. Silence is not consent.

The cost is not symmetric either. With the model loaded, the same
synthetic run takes ~5 minutes instead of ~2 seconds — about a hundred
times the wall time, on CPU alone. That is a defensible price for
arbitrating pairs you cannot otherwise promote, and an absurd one to pay
by default.

## Uninstall

MESH_SILOS creates everything it makes under the project (or `$MESH_OUT_DIR`) and
in a `.silos/` directory — plus, for the reasoner, a model under `models/`. To
remove it without leaving residue:

```bash
mesh_silos uninstall --dry-run    # print what would be removed; delete nothing
mesh_silos uninstall --yes        # actually delete it
mesh_silos uninstall --yes --include-models   # also the ~1 GB GGUF
pip uninstall mesh-silos          # then the package itself
```

`uninstall` never touches anything it did not create, and `--dry-run` deletes
nothing. The release gate (`tools/_verify_wheel_install.py`) asserts the
full lifecycle — build → install → `uninstall --dry-run` (residue untouched) →
`uninstall --yes` → residue `0` → `pip uninstall` — so "removes cleanly" is
checked, not claimed.

## Quick start

```bash
mesh_silos init                                 # create a project
mesh_silos silo add "csv:/data/customers.csv" --name crm
mesh_silos silo add "sqlite:/data/bank.sqlite" --name bank
mesh_silos weave                                # match the columns
mesh_silos export                               # write the artefacts
mesh_silos map                                  # render map.html
```

Or see it work end to end on synthetic data:

```bash
mesh_silos verify
```

To start the UI — the FastAPI backend serving the built frontend on a
single port:

```bash
python -m mesh_silos.launcher
```

---

## How a match is decided

Eight workers score every candidate column pair. Each emits evidence,
and `CandidatePair.promotion` combines them:

```
EXCLUDED         payroll data — never promotable
REDUCED          GDPR Art. 9 special-category data
MATCH            strong evidence, verified against actual values
CANDIDATE_LIKELY worth a human's time
NO               not the same thing
```

| Worker | Evidence | What it looks at |
| --- | --- | --- |
| `IdentifierWorker` | IDENTIFIER (strong) | both columns profile as the same strong type |
| `ValueOverlapWorker` | VALUE_OVERLAP (strong), VALUE_DISJOINT (negative) | whether the columns **share actual values** |
| `FrameworkWorker` | FRAMEWORK_GUIDED (strong) | the operator's declared entity vocabulary, from `data/intake/framework.yml` |
| `StructuralWorker` | FK_STRUCTURAL (strong) | Bloom-sketch set overlap |
| `DistributionWorker` | DISTRIBUTION | first-letter and length-bucket shape |
| `TemporalWorker` | TEMPORAL | date-range agreement |
| `EmbeddingWorker` | EMBEDDING | **not in `DEFAULT_WORKERS`** — consumes vectors from a backend you install via `mesh_silos.embeddings.set_backend`; with none installed it emits nothing |
| `LateralWorker` | PATTERN | shared column shape — gated, and often silent |
| `SemanticWorker` | SEMANTIC | the optional local LLM, only under `--with-llm` |

`FrameworkWorker` is context, not a verdict: it emits nothing when there
is no Knowledge Framework at `data/intake/framework.yml`, so a project
that never ran intake behaves exactly as it did before v0.8.0.

**VALUE_OVERLAP is the one that matters.** Two columns reach `MATCH`
on it only when values actually overlap. A perfect shape match with
zero shared values is not a match.

Negative evidence vetoes. Two lookup columns listing the same ten
cities overlap perfectly by construction — that carries no
information, and MESH_SILOS refuses to promote on it.

An algorithmic pair can be nudged across the threshold by the local
LLM, but only with high confidence **and** corroboration from the
algorithm. The model never gets a vote on its own — and it does not get
to vote at all unless you passed `--with-llm`.

---

## Performance

Measured on this machine, single CPU core, no GPU:

| Dataset | Wall time | Throughput | Notes |
| --- | --- | --- | --- |
| 3 000 000 rows across 3 CSVs | 6.0 s | 503 000 rows/s | +3.1 MB RSS |
| 20 000 rows, 4 silos | 12.0 s | — | full evidence graph |
| Same fixtures, rules only (default) | ~2 s | — | 23 MATCH, 0 SEMANTIC, GGUF never loaded |
| Same fixtures, `--with-llm` | ~5 min | — | 49 MATCH, 256 SEMANTIC records |
| Semantic inference (1.7B GGUF) | 3–60 s/call | — | opt-in tie-breaker only |

The two fixture rows are the same command on the same data with one
flag different, and they are the honest argument for the opt-in default:
roughly a hundred times the wall time for 26 extra `MATCH` on synthetic
data. They were measured on a laptop with a working `llama-cpp-python`
build rather than on the machine above. Without that build `--with-llm`
does not fail the run — the reasoner reports unavailable, emits
nothing, and you get the rules-only result.

Profiling samples up to 256 values per column and caches signatures by
`silo + asset + column + mtime`, so re-running after touching one silo
re-profiles only that silo. Memory is flat in the row count — the
weave never loads a silo into memory. The signature pass itself was
optimised in v0.8.45: cProfile showed three separate per-character
counts dominating, and counting once with `Counter.update` halved the
wall time on a 750k-row fixture (4.68 s → 2.36 s) with identical
signatures.

---

## Security posture

- **Air-gap enforced at import.** `socket.create_connection`,
  `socket.socket.connect` and `socket.getaddrinfo` are all blocked.
  `probe()` tests the real guard, so the compliance report cannot
  report "compliant" while the control is broken.
- **Read-only.** The connectors have no write path — verified by
  recording every statement they issue. SQL identifiers derived from a
  third-party file are validated before they reach a statement.
- **RBAC** — `steward`, `engineer`, `reviewer`, `auditor`, enforced by
  a declarative matrix that is tested cell-by-cell against the running
  application and cannot drift from the documentation.
- **Token revocation** — disabling an account invalidates its live
  tokens immediately, not at expiry.
- **Rate limiting** that is not evadable by rotating
  `X-Forwarded-For`, with separate budgets for failures and volume so
  a correct login never locks you out.
- **CSP without `unsafe-inline`** — the built frontend's inline
  bootstrap is allowed by exact SHA-256 hash, not by relaxing the
  policy.

MESH_SILOS enforces read-only in layers rather than merely declining to write —
see [Read-only on user data](SECURITY.md#read-only-on-user-data) for what
each layer closes. `mode=ro` is applied by the connectors themselves; you
do not have to add it. Give the job account a read-only database role as
well: that is the layer MESH_SILOS cannot supply, because it is the operating
system's to grant.

---

## Project layout

```
mesh_silos/
  connectors/    read-only adapters: csv, json, sqlite, parquet, xlsx, sql, cloud
  fixtures/      synthetic fixture builders, shipped in the package
  profilers/     column profiling and the signature cache
  matching/      the eight workers and the orchestrator
  outputs/       crosswalk, golden records, exports
  compliance/    control generators, signed audit log, readiness scoring
  slm/           local GGUF reasoner and the training pipeline
  security/      the air-gap guard
backend/         FastAPI app, auth, RBAC, jobs
frontend/        Next.js UI, two layers: Operations and Governance
tools/           benches, verifiers, fixture builders
```

The UI is split into two layers because the two audiences ask
different questions:

- **Operations** (data steward) — where is my data, what got matched
- **Governance** (DPO, auditor) — can I prove compliance, who decided

---

## Development

```bash
pip install -e .[dev]
pytest tests               # 2403 tests collected (count it yourself: pytest tests --collect-only -q)
ruff check .
cd frontend && npm install && npm run build
```

After any frontend build, refresh the CSP allow-list — Next inlines
build-specific data, so stale hashes stop the app hydrating:

```bash
python tools/csp_hashes.py --out-dir frontend/out --write mesh_silos/backend/csp_hashes.json
```

Release gates worth running before publishing:

```bash
python tools/_verify_wheel_install.py  # the installed package works (build→install→uninstall)
python tools/build_standalone.py       # the standalone folder builds and self-tests (no Python needed to run)
python tools/_verify_readme.py         # every documented command runs
python tools/_verify_audit_chain.py    # the signed chain is tamper-evident
python tools/_verify_csp.py            # no inline script is CSP-blocked
python tools/_audit_stubs.py           # no dead-end function or placeholder (also run by the suite)
python tools/_verify_all_pythons.py    # the suite passes on 3.11-3.14
python tools/_verify_extras_matrix.py  # every extra installs or degrades with a message
python tools/_verify_real_db_engines.py # the connector reads real Postgres/MySQL servers
python tools/_verify_llm_inference.py  # the local LLM infers, deterministically, audited
python tools/_verify_ocr.py            # local OCR reads a bitmap and redacts PII
python tools/_measure_weave_budget.py  # the weave stays within its written time/memory budget
python tools/gen_sbom.py > sbom.json   # SBOM derived from pyproject (never stale)
python tools/_smoke_ui.py              # a real browser renders every route; it hydrates; no clock says 1970
python tools/_scan_secrets.py          # no credential-shaped text in the tracked tree
bandit -c .bandit -r mesh_silos -q -ll   # no medium+ static-analysis finding
pip-audit --strict                     # no known CVE in the installed dependency set
python tools/ci.py frontend            # lint + typecheck + build + the two frontend harnesses
```

`tools/_smoke_ui.py` is the one that is worth understanding. It renders the
real interface in a real browser, because three defects shipped in 0.8.58 that
1393 Python tests passed through — a stale CSP hash file that stopped the app
hydrating, a paged response typed as an array, and epoch seconds read as
milliseconds. None of those is visible without a browser. It skips (with a
loud message) when no Chrome or Chromium is present, and states in its own
output which layers assert what.

A pre-commit hook runs the secret scanner and `ruff` on staged files:

```bash
pip install -e .[security] && pre-commit install
```

The hooks are all `language: system` — never a cloned hook repository — so
`pre-commit install` works on a machine with no network, which is the point of
the product.

Some of these need external resources (a reachable Postgres/MySQL server —
any server works, a container is only one way to get one; a GGUF model +
`llama-cpp-python` for the LLM; Tesseract for OCR); each reports
**MISSING** with the exact hint rather than passing when its resource is
absent. **Docker is not required** — by the product or by any check here:
`pip install mesh-silos[all]` is the whole install, and
`tools/_verify_wheel_install.py` proves the built wheel boots the ASGI
server and serves the UI with no container runtime. `make sbom` wraps the
SBOM generator.

See [`docs/RUNBOOK.md`](docs/RUNBOOK.md) for deployment and
diagnostics, [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the
design, and [`CONTRIBUTING.md`](CONTRIBUTING.md) before opening a pull
request.

---

## Known limitations

Stated plainly, because you will find them anyway. The full list,
verified against the code, is in
[`docs/LOOSE_ENDS.md`](docs/LOOSE_ENDS.md).

- **`weave.json` is now byte-reproducible; `audit.jsonl` cannot be.** This
  one used to say the opposite and was wrong. Two `mesh_silos verify` runs on the
  bundled fixtures produce **11 of the 12 top-level artefacts byte for byte
  identical, `weave.json` included**. Before v0.8.24 the orchestrator filled
  the evidence graph in completion order and the files genuinely did differ;
  it now consumes the worker futures in submission order, so the ordering is
  fixed rather than merely sortable. The twelfth is `audit.jsonl`, which
  carries a wall-clock timestamp and an ephemeral Ed25519 signing key and
  therefore *cannot* be byte-identical between runs — its `prev`/`pub` hash
  chain differs even when every decision payload is identical. The
  `compliance/` documents also embed their generation timestamp. So: compare
  the eleven, and treat `audit.jsonl` as a chain to verify, not a file to
  diff.
- **`LateralWorker` is still not a two-hop traversal**, but it no longer
  claims to be one in its output. It used to emit an ungated `PATTERN`
  with `score=0.0` for all 595 pairs on the bundled fixtures, which made
  the `medium_count >= 2` gate meaningless — a witness that always says
  yes, with a value of zero. It now gates on shared column shape (same
  detected type, overlapping value-length range) and says nothing when
  the gate does not pass: 33 emissions on those same fixtures instead of
  595. Note the denominator, which has also changed: the bundled fixtures now
  score **363 candidate pairs**, so the 595 quoted above is the old, larger
  pair count and is history rather than the current run. A real two-hop
  walk still needs the partially-built evidence
  graph inside `evidence()`, which the `Worker` protocol does not
  expose. That is a protocol change, not a worker change, and it has not
  been made.
- **The inference log now exists**, with one caveat. Each SLM call is
  recorded to `out/inference_log.jsonl` — canonical input hash, prompt,
  raw output, verdict, the sha256 of the weights actually opened, and
  what the call contributed — hash-chained like `audit.jsonl`. Cache
  hits are logged too, flagged as such. The caveat is that an entry
  records what the *reasoner* contributed, which is not the promotion
  the orchestrator then applied; the two are different steps and the log
  only covers the first.
- **No encryption at rest, and no secure deletion.** The compliance
  documents say so rather than claiming otherwise.
- **The exporters are structurally validated, not tool-validated.**
  `mesh_silos/fabric/` holds nine route exporters across eight modules — SQL, dbt,
  Cypher, Power BI, Tableau, Looker, OpenMetadata, and one module emitting two
  (data quality: Great Expectations *and* SodaCL) — driven by a shared
  crosswalk. They are not all reached the same way, and the distinction
  matters if you are counting: `mesh_silos export --emit` accepts **sql, dbt and
  cypher**; the other six are registered in `mesh_silos/fabric/registry.py` for
  programmatic use and are not CLI flags. `mesh_silos/extractors/` holds PDF, DOCX
  and OCR. They emit real artefacts and the test suite parses those artefacts
  back, but no Power BI Desktop, Tableau, Looker, Soda or OpenMetadata instance
  exists in this air-gapped environment, so nothing here claims those
  tools open the output. DOCX extraction is stdlib-only; OCR reports
  whether a document carries a text layer rather than guessing.
- The cloud connectors are covered against mocked cursors; their
  drivers are not exercised here.
- The master prompt mandates Mistral-7B and DeepSeek-R1 as SLM-1 and
  SLM-2. MESH_SILOS ships a 1.7B EuroLLM instead, because the mandated
  models are heavier than a laptop-class, EU-hosted deployment. That
  is a deliberate deviation, not a fulfilment.
- The rate limiter and the logout denylist live in process memory; a
  multi-worker deployment needs shared state for both.
- `backend/` is distributed as a top-level package, which is a
  namespace collision hazard in site-packages.

## Licence

[EUPL-1.2](LICENSE).
