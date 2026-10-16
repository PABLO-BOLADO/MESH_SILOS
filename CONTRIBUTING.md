# Contributing to MESH_SILOS

Thanks for looking. This guide is written by the maintainer, who has been
wrong before — the 0.6.1–0.6.5 and 0.7.1 patches exist because bugs were found
*after* being called done (see [CHANGELOG.md](CHANGELOG.md), and note those
patches shipped without release notes or tags, so the commit subjects are all
that survived). Read §7 before you change anything: some things in this repo
look like defects and are not.

MESH_SILOS is licensed under **EUPL-1.2** (see [LICENSE](LICENSE)). By contributing
you agree your contribution is licensed under it.

---

## 1. Set up the dev environment

Python **3.11+**. There is no compiled step in the core package.

```bash
git clone https://github.com/PABLO-BOLADO/MESH_SILOS
cd MESH_SILOS

python -m venv .venv
.venv/Scripts/python -m pip install -U pip          # Windows
# source .venv/bin/activate && pip install -U pip   # POSIX
.venv/Scripts/python -m pip install -e ".[dev]"
```

`make venv` does the same thing and prefers `uv` when it is on the `PATH`.

The extras are deliberately split (`pyproject.toml:68-168`):

| Extra | Installs | Why it is separate |
| --- | --- | --- |
| `.[dev]` | pytest, coverage, httpx, ruff | what CI and contributors need |
| `.[cloud]` | snowflake-connector-python, google-cloud-bigquery, databricks-sql-connector | warehouse drivers; a missing one degrades to "scheme unavailable" rather than breaking the connector package |
| `.[llm]` | llama-cpp-python (the engine) | a `py3-none-<platform>` ctypes wheel: **no compiler needed** (0.3.x). The model is separate (~1 GB); `.[llm-tools]` adds the HuggingFace/GGUF download+convert tooling |
| `.[train]` | torch, transformers, peft, trl, bitsandbytes | GPU-host only and multi-GB |
| `.[all]` | everything installable on any platform | used by `make venv` |

`[all]` **deliberately excludes two things**, because including either makes
`pip install "mesh-silos[all] @ git+https://github.com/PABLO-BOLADO/MESH_SILOS"` fail on
a clean machine (`pyproject.toml:145-158`):

`[all]` **deliberately excludes `train`** — the GPU-only authoring path, where
torch + bitsandbytes are multi-GB and a CPU host cannot use them. (Older
releases also excluded `llama-cpp-python` because it appeared to need a
toolchain; 0.3.x ships ctypes wheels, so `[all]` now includes the engine.)

So `pip install "mesh-silos[all]"` gives the connectors, the engine and PDF
intake; `pip install "mesh-silos[all,dev]"` adds the test tooling. There is no
`sql` extra — SQLAlchemy is a hard runtime dependency.

The frontend is a separate Next.js app and is **not** part of the Python package:

```bash
make frontend      # npm ci --no-audit --no-fund && npm run build
```

That writes `frontend/out/`, which is what the backend serves as static files.
Skip it if you are only touching the matching engine.

---

## 2. Run the tests

Two entry points, and they are not equivalent.

```bash
make test                    # python scripts/run_tests.py -v   (stdlib unittest)
.venv/Scripts/python -m pytest tests/unit tests/integration -q
```

**Use `make test` for release work.** `scripts/run_tests.py` exists because the
release gate has to pass on a bare interpreter with no `pip install`
(`scripts/run_tests.py:1-10`). It discovers `unittest.TestCase` classes only.
pytest works because every test file is a normal `unittest.TestCase`, but a
pytest-only feature will not be seen by the release gate.

```bash
make coverage                # coverage run --source=mesh_silos,backend ... --fail-under=85
make air-gap                 # python -m mesh_silos check-air-gap
make verify                  # test + air-gap + demo
```

`make verify` is the canonical release check: it rebuilds the synthetic-bank
fixture, runs the suite, runs `mesh_silos verify` end-to-end, and writes the
SHA-256 chain-of-custody over the artefacts.

Two things to know before you trust a green run:

- The test process sets `MESH_ALLOW_NETWORK=1` (`scripts/run_tests.py:24`).
  The air-gap guard is deliberately *off* during tests, because pyarrow and the
  sqlite drivers may touch sockets internally. The guard is covered by its own
  test and by `make air-gap`.
- Tests that need the GGUF model skip themselves when it is absent. On a
  checkout without `.venv-llm`, four reasoner tests are skipped, not failed.

### The four release verifiers

These are not pytest tests and they are not part of `make verify`. They are
release gates; run them before you tag:

```bash
python tools/_verify_csp.py           # no unsafe-inline, no remote origins, hashes match the build
python tools/_verify_readme.py        # documented commands exist, no stale counts
python tools/_verify_audit_chain.py   # weave.json audit hash chain is intact
python tools/_verify_wheel_install.py # the built wheel imports and runs outside the checkout
```

`_verify_csp.py` compares `mesh_silos/backend/csp_hashes.json` against a **built**
`frontend/out/`. If you have not run `make frontend` (or the build is older
than the checked-in hashes) it exits 1 and tells you to regenerate with
`python tools/csp_hashes.py --out-dir frontend/out --write mesh_silos/backend/csp_hashes.json`.
That is the gate working, not a defect. `_verify_wheel_install.py` drives the
whole lifecycle — build (wheel **and** sdist) → isolated install → acceptance
→ `uninstall` → `pip uninstall` — and compares the wheel's UI payload to the
staged export byte for byte. It builds with `uv build` when `uv` is on
`PATH` (so it runs happily from a `uv`-created `.venv`, which has no `pip`),
and falls back to `python -m build` then `pip wheel`, which do need `build`/
`pip` in the driving interpreter. It is slower than it used to be because it
now also proves the sdist installs and that removal leaves nothing behind.

`tools/ci.py` runs them in the same order it releases in. If you change the CSP
policy, the frontend build, the audit format or the packaging, run all four —
those are exactly the four things they exist to catch.

---

## 3. Code conventions

Ruff is the only linter, configured in `pyproject.toml`:

- `line-length = 120`
- `select = ["F", "E", "I", "B"]` — pyflakes, pycodestyle *errors* (not the W
  warnings), isort, bugbear.
- `ignore = ["B008", "B904", "B905", "B007"]` — these four are FastAPI/argparse
  idioms. `B008` in particular is `Depends(...)` in a default argument, which is
  how FastAPI is *supposed* to be written.
- `frontend`, `tests`, `vendor` and `.venv` are excluded from linting. Tests are
  excluded on purpose: the parametrized assertions are long and reflowing them
  hurts the failure message more than it helps the line length.

```bash
.venv/Scripts/python -m ruff check .      # the whole gate
```

`ruff format` is **not** part of the gate and must not be run over the tree.
It was withdrawn in 0.8.37: it was red on 66 files, reformatting them buried
a security fix in ~1400 unrelated lines, and it moves lines, which
invalidated 29 `file:line` citations at once. This project lints; it does not
reformat. See `tools/ci.py:step_lint`.

### The per-file-ignores are load-bearing

Each one exists because of a specific reason. Do not "clean them up" casually.

| File | Ignore | Why |
| --- | --- | --- |
| `mesh_silos/cli.py` | `E402` | The air-gap socket guard is installed **before** anything that could open a socket. The late imports are the security mechanism working. Moving them up silently defeats the guard. |
| `mesh_silos/launcher.py` | `E402` | Resolves the FastAPI app lazily so a module reload cannot desynchronise the mounted routes. |
| `mesh_silos/connectors/sqlalchemy_connector.py` | `E402` | Optional dependency imported inside `try/except`, so a missing driver degrades to "this scheme is unavailable" instead of breaking the whole connector package. |
| `mesh_silos/backend/auth.py` | `E501` | The role matrix is a Markdown table in the docstring, and a test asserts it matches `render_role_matrix_doc()` byte for byte. Reflowing it breaks the test *and* the table. |
| `mesh_silos/compliance/generators.py` | `E501` | Markdown control tables written into the compliance report. Wrapping a cell misaligns the rendered table. |
| `mesh_silos/profilers/cache.py` | `E501` | One long SQL statement; splitting it obscures the query. |
| `mesh_silos/viz/map_html.py` | `E501` | Generated HTML/JS where line breaks change behaviour. |
| `tools/_*.py` | `E402`, `F401` | Glue scripts legitimately import late; `F401` is how they pull CLI arguments out of `tools/`. |
| `tools/*` | `PLW1510`, `S603`, `S607` | These scripts legitimately `subprocess.run` their own sibling tools. Note these three codes are not in `select = ["F", "E", "I", "B"]`, so today they are inert; they are kept as a declaration of intent for a future widening of `select`. |

---

## 4. How to work on a bug: test first, then fix, then mutate

This is the habit that produced the 0.6.x releases, and it is the reason they
contain named defects instead of vague "improvements".

1. **Write the failing test first.** It must fail for the reason you are fixing,
   and the failure message must say what the product *should* have done. A test
   that fails for an unrelated reason is worse than no test, because it will be
   "fixed" later by something unrelated.
2. **Fix the smallest thing that makes it pass.**
3. **Mutation-check the fix.** Revert the fix, leave the test in place, and
   confirm the test goes red again. If it stays green, the test is not testing
   the fix and you have found a hole in your own work.
4. Only then commit.

Step 3 is not optional here, and the history shows why:

- v0.6.4 shipped rate limiting and token revocation *verified by mutation* —
  the middleware was written so that removing it turns a specific test red.
- The `test_version_matches_cli_output` test used to assert a hardcoded `"0.1"`,
  so it failed on every release from 0.1.1 onward and the team learned to
  ignore it. It now asserts the version the package actually reports
  (`tests/integration/test_cli.py:39-44`). That comment is in the test on purpose.

**A green suite is not evidence.** The 0.6.5 release exists because the shipped
UI was a blank page while every test passed — the tests covered the API, and
nothing covered "does the built page actually load data".

---

## 5. Adding a connector

The registry is **import-time**. `mesh_silos/connectors/__init__.py` imports each
connector module eagerly, and each module registers itself at import:

```python
from .registry import CONNECTORS, register

@register
class MyConnector:
    ...
```

There is no plugin discovery, no entry points, no filesystem scan. A connector
that is not imported in `mesh_silos/connectors/__init__.py` does not exist, and a
typo in that file is a hard import error, not a silent skip. When you add a
connector, add the import there in the same commit.

The contract every connector honours:

- **Read-only.** `SQLiteConnector` opens the file as `file:{path}?mode=ro`
  (`mesh_silos/connectors/sqlite_connector.py:40-44`) — the database *cannot* be
  written by MESH_SILOS, it is not a policy, it is enforced by the driver. The SQL
  connectors emit `SELECT`/`information_schema` queries only. A connector that
  can write is out of scope for this project; we do not move data.
- **No data leaves the process.** No connector makes a network call. Profiling
  reads up to `max_rows_per_column` rows per column and discards them.
- **Table and column names are untrusted input.** This is not theoretical:
  v0.6.2 was a SQL injection through untrusted table names, shipped as
  MATCH-level false positives. Identifiers are validated against a strict
  pattern and interpolated, never string-concatenated into SQL. Copy
  `sqlalchemy_connector.py` and follow it exactly.
- **Hostile tables are skipped, not fatal.** One table that does not exist
  should be logged and skipped so the other tables still get profiled. There is
  a test for exactly this (`tests/unit/test_cloud_connectors.py:306`).
- **Namespace is part of identity.** Every asset carries `schema` and
  `catalog` (empty strings when the source has none — CSV, SQLite, XLSX), and
  `iter_rows`/`values` take `*, schema="", catalog=""`. This is not optional
  decoration: a warehouse holds `ventas.orders` and `staging.orders` as two
  different tables, and a connector that flattens them merges their columns
  into one node in the evidence graph. A connector that reflects only its
  default schema is incomplete — enumerate every schema and every view
  (`SQLAlchemyConnector.assets()` is the reference).

A new connector ships with at least one synthetic test that emits real evidence
against the synthetic-bank fixture. A connector whose tests only mock the
database is not done — see §7 on the cloud connectors.

---

## 6. Commit messages

This repo does **not** use Conventional Commits, despite what an older version
of this file claimed. Follow the actual history:

```
v0.7.2 — the installed package works, which the checkout never proved
v0.6.2 — SQL injection via untrusted table names; MATCH-level false positives
Promote the release verifiers into tools/ and make them robust
Regenerate the CSP allow-list for the v0.7.0 build
Formatting: blank-line normalisation in SECURITY.md and run_tests.py
Ignore stray commit-message scratch files
```

The pattern: an imperative subject line, and for anything that fixed a real
defect, **name the defect**. `v0.6.5 — the shipped UI was a blank page; four
product pages did not exist` is a better commit message than
`fix: frontend issues`, because it tells the next person what to be afraid of.

Every commit leaves the suite green. Release commits that change version do
not: they bump `pyproject.toml` and `mesh_silos/__init__.py` in one commit so the
built wheel and the source tree never disagree.

Branch naming: `feat/<slug>`, `fix/<slug>`, `release/<version>`.

---

## 7. What we do not accept

These are the rules that make the rest of the claims worth anything. They are
not style preferences, and a PR that breaks one is rejected regardless of how
good the rest of it is.

### 7.1 No `unsafe-inline` in the CSP

`tools/_verify_csp.py:99-100` fails the build if `unsafe-inline` appears in the
script-src directive. This is not pedantry: the CSP is the control that stops a
malicious cell value from becoming JavaScript in the map page. `unsafe-inline`
would hand that back. If you need a script or style that CSP rejects, the fix
is a nonce or a hashed allow-list entry — `tools/csp_hashes.py` regenerates
those from the frontend build, and `csp_hashes.json` is checked in. Add a
hash; do not add an escape hatch.

### 7.2 No circular golden set

A golden set that is *derived from the thing it is supposed to score* is a
ruler that measures itself.

**This section used to state the consequence wrongly, and the correction
matters.** It said the score is "`F1 = 1.0` by construction, every time,
forever — and it will keep reporting 1.0 after the worker that produced the
evidence has been broken". Measured 2026-10-08 by suppressing
`ValueOverlapWorker`: `public_data` went 148 labelled pairs → 147 with F1 →
`None`, and the bank fixture 46 → 23 with F1 → `None`. The reference does not
survive a broken matcher; it disappears with it. That is worse than a stable
number, because it looks like a result rather than the absence of one. So the
rule is unchanged — truth must come from somewhere the pipeline does not read —
but "it stays 1.0" was the wrong thing to be afraid of.

**Current state: fixed for the synthetic fixtures in v0.8.65.**
`mesh_silos/fixtures/ground_truth.py` declares groups of columns that provably
hold one shared set of values (plus pairs known to differ), the fixture's own
generator declares its own, and
`tools/golden_set.py::truth_from_ground_truth` labels from that.
`golden_bench.py --truth auto` uses it whenever one ships, and prints which
source it used; `--truth derived` forces the old circular path, whose docstring
says plainly what it is.

Three rules if you add a declaration:

- The declaration lives in **code next to the generator, not as a `golden.json`
  beside the silos**. A `.json` in that directory is itself a silo, so every
  scan would weave the answer key into the data it measures.
- Disjointness is declared as **explicit pairs**, never as a set of
  mutually-different columns. The first draft of the bank's declaration used
  sets and its own `GroundTruth.__post_init__` refused it: the Spanish NIF is
  written to four columns, so a set-based claim would have asserted that two of
  them differ from each other.
- **Verify the declaration against the built data.**
  `tests/unit/test_ground_truth.py` builds the fixture and reads it back,
  checking each group for really-identical value sets and each disjoint pair
  for a really-empty intersection. An unverified truth is worth nothing, and
  `tools/golden_bench.py` refuses to print a score when the declaration matched
  none of the weave's columns rather than computing a number over an empty
  reference.

`derive_truth_from_evidence` is still the only option for a dataset that ships
no declaration, and it is still circular. Do not quote its F1 as an accuracy
figure; a deployment with a real key relationship can supply one through
`load_ground_truth(path)`.

### 7.3 No hardcoded compliance score

There used to be a `score = 98` in the compliance generator. It is gone.`mesh_silos/compliance/readiness.py:1-21` explains why: a self-awarded number is not
an assessment, and publishing one is a compliance liability. Every score is now
computed from evidence that exists in the artefacts —
`mesh_silos/compliance/readiness.py:_score` returns `0.0` when there are no controls,
rather than defaulting to a flattering value. If you add a control, it must be
derived from something the pipeline actually did, and it must fail closed.

### 7.4 No artefact set that differs between entry points

`export` and `verify` wrote **different artefact sets** from v0.7.1 to v0.8.66
while `cmd_export`'s docstring claimed the opposite, and nothing checked. `export`
— the command the README tells an operator to run on their own silos — omitted
the compliance bundle: DPIA, DPA, EU AI Act Annex IV, ENS readiness. The only
command that produced a DPIA was `verify`, which ignores the operator's data and
weaves the bundled synthetic fixture.

The rule: the set has **one definition**, `mesh_silos/outputs/artefact_set.py`
(`PRODUCED_BY_EVERY_PATH`), every entry point calls the same writers, and
`tests/integration/test_artefact_set_parity.py` runs the commands and compares
what lands on disk. If a legitimate difference exists, declare it in `VERIFY_ONLY`
with the reason; the test asserts the difference **equals** the declaration, so an
undocumented gap fails. See also
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) §8.15.

Two related rules, both learned the hard way in the same audit:

- **Pass the full pair list to the compliance generators, not the promoted
  subset.** They count `EXCLUDED` and `REDUCED` promotions in what they are
  handed, and neither can be in the subset by definition — so a DPIA reported
  "0 pair(s) excluded" while a payroll column had been withheld. Safe because the
  generators read only promotion counts and silo names off the pairs, never a
  column name; keep it that way.
- **Never hash a timestamped artefact into `artefacts.sha256`.** The audit log
  and the compliance bundle embed a generation time, so a manifest covering them
differs on every run and certifies nothing. The rule is `NOT_HASHED` in the
  product code, not a comment in a test.

### 7.5 No stubs, and no unverified claim of "no stubs"

This rule has been in this file for several versions and nothing enforced it.
`tools/_audit_stubs.py` does now, and `tests/unit/test_no_stubs.py` runs it as
part of the suite.

It classifies by **reachability**, not by spelling, because grep cannot tell the
two apart: `raise NotImplementedError` is the correct way to write a
template-method hook and `...` is the correct body for a `Protocol` method. A
checker that flags those is one people disable — which is how a real stub
survives beside a loud false positive.

The test also pins the classification itself: a `Protocol` method must pass, an
unoverridden `raise NotImplementedError` must fail. If you add an exception, put
it in `ALLOWED_PLACEHOLDERS` **with the reason**, the way `.bandit` skips are
justified.

### 7.6 No container runtime in any executed path

The product and the suite must run with no Docker installed; this machine has
no daemon, and a gate that is permanently skipped measures nothing.

`tests/unit/test_no_container_runtime_required.py` walks the AST for any executed
call whose literal argv names a container runtime, and asserts shipped code never
consults one before deciding what to do. `Dockerfile`,
`docker-compose.yml` and the `docker run` recipe in
`tools/_verify_real_db_engines.py`'s docstring all stay: **a recipe a human runs
is fine; a subprocess call is not.**

### 7.7 Two more you will run into

- **`llama-cpp-python` does not have a Windows wheel.** It needs CMake and a C
  toolchain, so `[all]` deliberately excludes it and the `.[llm]` extra
  exists for people who have built it. Do not "fix" this by
  making `[all]` include it; that breaks install on Windows for everyone.
- **The cloud connectors are tested against fake cursors, not real drivers.**
  Snowflake, BigQuery and Databricks are exercised with recording fakes
  (`tests/unit/test_cloud_connectors.py:1-55`) that capture the SQL. That proves
  the SQL is correct; it does **not** prove the connector works against a real
  warehouse. Do not describe cloud support as tested end-to-end.

---

## 8. `mesh_silos init` no longer eats your README

**This used to be a trap and is not any more.** `cmd_init` used to write
`README.md` unconditionally, and `tests/integration/test_cli.py:51-54` still
runs `mesh_silos init` with the **repository root as the working directory**
(`_run` pins `cwd=str(ROOT)`, line 27) — so the README really is in the blast
radius. What changed is the other side: as of **v0.7.3** `cmd_init` leaves a
pre-existing `README.md` alone and reports that it did
(`mesh_silos/cli.py:363-366`). It used to replace a 10 KB README with a two-line
stub on every full run, repeatedly; that was recorded as B-01 in
[docs/AUDIT.md](docs/AUDIT.md) and it destroyed the README three times.
`mesh_silos.json` got the same guard in v0.8.9.

Verified here — with a `README.md` already in the directory:

```
$ mesh_silos init
[init] kept the existing C:\...\out\docfix_init\README.md (27 bytes).
Created mesh_silos project at C:\...\out\docfix_init.
```

The file was still 27 bytes with its original contents afterwards. Run the
suite as often as you like; there is nothing to restore.

What *is* still true: `mesh_silos init` creates `mesh_silos.json` and a README stub in
any directory that has neither. Do not run it in a directory you care about
and have not looked at.

---

## 9. Honest state of the project

MESH_SILOS is **not** "production ready", and a contributor should not make it sound
like that. The evidence-type items below were re-measured against the working
tree; the rest are carried forward from 0.7.2 and have not been re-checked
here.

- ~~Two declared evidence types are never emitted~~ — **resolved, and it was
  never as bad as it sounded.** `LATERAL_2HOP` was not "declared but never
  emitted": it was *deleted* from `mesh_silos/core.py` in v0.7.5, along with
  `FRAMEWORK_GUIDED`, precisely because a declared strong signal that can never
  fire is worse than an absent one (`mesh_silos/core.py:144-157`). A test pins it
  out (`tests/unit/test_evidence_types_reachable.py:76`). `FRAMEWORK_GUIDED`
  came back in v0.7.8 **as an implementation** — `FrameworkWorker` reads the
  intake's Knowledge Framework and emits it at
  `mesh_silos/matching/workers/framework_worker.py:264`. Measured on the bundled
  fixture with a `framework.yml` declaring `dni` and `contact_nif` as two
  identifiers of the critical entity `cliente`: **1 `FRAMEWORK_GUIDED`
  record.** It emits nothing when no framework exists, which is the correct
  behaviour and not a defect.
- ~~`FK_STRUCTURAL` never fires because the bloom pre-pass was never
  written~~ — **resolved in v0.7.4.** The pre-pass is
  `mesh_silos/matching/orchestrator.py:136-142`: it sketches only identifier-like
  columns with real cardinality. Measured on the bundled fixture:
  **21 `FK_STRUCTURAL` records** from `structural_worker_v1`.
- `backend/` is shipped as a top-level package and collides with anything else
  installed as `backend`.
- The golden set is circular (§7.2).
- Cloud connectors are unverified against real warehouses (§7.4).

The full list, with file and line references, is in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) §8. If you fix something on that
list, say so in the commit message with the evidence that it is fixed.
