# MESH_SILOS - Open items

> What is **not** done, as of **v0.8.68 (2026-10-21)**. Every item below was checked
> against the code; nothing here is carried forward from a plan.
> Sections titled "resolved in vX" are kept so the resolution and its
> evidence stay on the record; they are not open items.
>
> This file previously claimed "everything in Sprints 1–6 is
> implemented", listing dbt / Cypher / Power BI / Tableau / Looker
> route exporters and a `FrameworkWorker`. None of them existed:
> `mesh_silos/fabric/` and `mesh_silos/extractors/` contain only an
> `__init__.py`, and no `class FrameworkWorker` exists anywhere. A
> false open-items file is worse than none — it invites someone to
> rebuild what exists and to assume what does not.

## Shipped

Everything here was verified in the working tree:

* **Matching** — eight workers with real evidence
  (`IdentifierWorker`, `ValueOverlapWorker`, `FrameworkWorker`,
  `DistributionWorker`, `TemporalWorker`, `LateralWorker`,
  `StructuralWorker`, `SemanticWorker`), the promotion
  rules, and negative evidence that vetoes.
* **Connectors** — csv/tsv, json, sqlite, parquet, xlsx, and SQL
  (Postgres/MySQL/MSSQL/Oracle via SQLAlchemy) plus Snowflake,
  BigQuery and Databricks. All self-registering; none unavailable.
* **Pipeline** — `weave`, `export`, `map`, `verify`, artefacts, the
  signature cache.
* **Compliance** — Ed25519-signed hash-chained audit log, DPIA / DPA /
  Annex IV generators, and readiness scores computed from the run.
* **Security** — the air-gap guard with an honest `probe()`, CSP
  without `unsafe-inline`, RBAC with an executable role matrix,
  token revocation, rate limiting that resists header rotation.
* **Server** — FastAPI backend, Next.js UI in two layers, session
  guard and sign-in, packaged fixtures.

## Not done

> **See also [`UPGRADE_AUDIT.md`](UPGRADE_AUDIT.md)**, written at v0.8.63. That
> audit covers four gaps this file did not: the identity model has **no schema
> level** (so `ventas.orders` and `staging.orders` collide); the pipeline has
> **no ceiling** on tables, columns or pairs (a 5,000-table warehouse is
> expected to blow up, not truncate); the Silos screen renders **one DOM row per
> column of every table** with no pager; and the product has **no transitive /
> bridge relationship** — a table that links two silos is not shown, and the
> only union-find that could (`fabric/route_model.py`) is export-only. It also
> records that the documented `sqlalchemy+<dialect>+<driver>` form is rejected
> by `POST /api/silos` while the CLI accepts it.

### The open items this release leaves, with an owner and a file

Every entry names who owns it and the file where it would close. An item with
neither is a wish, and a wish in this file is what made it untrustworthy once
already.

| item | state | owner | closes in |
| --- | --- | --- | --- |
| ~~`/api/pairs` has no contract test~~ | **CLOSED** — `f78437b`: `tests/integration/test_pairs_contract.py`, 17 tests, wove for real | BACK | done |
| 66 `except` handlers classified but unjudged | **DECLARED** — 216 walked, 11 read, 3 wrong and fixed | BACK | `docs/BACKEND_AUDIT.md` §A2 |
| `mesh_silos/backend/app.py` at 3 384 lines | **OPEN, P3** — the remedy is named, the move is not made | BACK | `mesh_silos/backend/audit.py` + `mesh_silos/security/csp.py` |
| Dependencies carry lower bounds only | **OPEN, P3** — the right trade, recorded | BACK | `pyproject.toml` (§A10-3) |
| `verify()` raises for a missing file and a directory | **OPEN, P3** — every in-tree caller wraps it; the contract is the tuple | BACK | `mesh_silos/compliance/signed_audit_log.py` (§A5-4) |
| CSRF skips a disallowed `Origin` | **P2** — the bearer token is unreadable cross-origin, which the same test measures | BACK | `mesh_silos/backend/app.py` (`CSRFMiddleware`) |
| The UI budget's confinement check is vacuous | **OPEN** — cytoscape is in no route's initial HTML since `80ae6e9`, so `carried by (none) ok` proves nothing | BACK | `tools/_measure_ui_budget.py` |
| `/results` at 313.0 KB against a 320 KB ceiling (97.8 %) | **MEASURED, not a defect** — the margin is the finding | FRONT | `frontend/app/results/page.tsx` |
| The three live servers | **`[MISSING]`** — reachability and drivers, not code | BACK | `tools/_live_engines_e2e.py` |

### Live database servers — a **known limitation with a named remedy**

Three connectors are implemented, registered and unit-tested, and **have never
run against a real server on this machine**. That is a limitation of the host,
not a pending task: there is nothing left to write before trying them, only
something to *have*.

| engine | state | exact reason, measured `[M]` | remedy |
| --- | --- | --- | --- |
| PostgreSQL | `[MISSING]` | `psycopg.errors.ConnectionTimeout: connection timeout expired` on `127.0.0.1:55432`. `psycopg` **is** installed, so this is reachability, not a missing driver. | `docker run -p 55432:5432 postgres:16`, or point `$MESH_TEST_PG_URI` at a reachable instance |
| MySQL | `[MISSING]` | `pymysql.err.OperationalError (2003): Can't connect to MySQL server on '127.0.0.1' ([WinError 10061])` on `:53306`. `PyMySQL` installed. | `docker run -p 53306:3306 mysql:8`, or `$MESH_TEST_MY_URI` |
| MongoDB | `[MISSING]` | `ServerSelectionTimeoutError: No servers found yet` on `127.0.0.1:57017`. `pymongo` installed. | `docker run -p 57017:27017 mongo:7`, or `$MESH_TEST_MONGO_URI` |

The command that closes it is `python tools/_live_engines_e2e.py`, and its exit
code is the whole point:

```
[SKIP] no live server was reachable (3 missing).
This tool proves a property about live engines and did NOT prove it.
A SKIP is not a pass.
```

**`EXIT=3` is a declared SKIP, not a green.** No document in this repository may
count these three as verified, and this one does not. The same treatment applies
as to OCR (needs the Tesseract binary) and to SQL Server through `pyodbc` (needs
a system ODBC driver): the code is there, the capability is not claimed, and the
thing that would change the answer is named.

**What *is* proven without a server**, so the gap is not read as wider than it
is: the SQLAlchemy connector runs end to end against a real SQLite database
through `sqlalchemy+sqlite:///…` in the same sweep — 38 candidate pairs `[M]` —
which exercises DSN parsing, `create_engine`, Inspector reflection, the
read-only `on_before_cursor_execute` guard and the schema enumeration. What that
does **not** prove is that the SQL emitted is valid PostgreSQL or MySQL; the
statements on the wire are the SQLite dialect's.

### Route exporters — resolved in v0.8.1

An earlier version of this file claimed the `routes_to_*.py` modules were
absent. They are not. `mesh_silos/fabric/` carries nine exporter functions
across eight modules — SQL, dbt, Cypher, Power BI, Tableau, Looker,
OpenMetadata, and Great Expectations + SodaCL — driven by a shared
crosswalk, plus `registry.py`, `_crosswalk.py`, `identifiers.py`,
`route_model.py` and `route_export.py`. `__init__.py` is 1460 bytes.

What is still true is the weaker claim: every exporter is structurally
validated. The tests parse the emitted artefacts back, but no Power BI
Desktop, Tableau, Looker, Soda or OpenMetadata instance exists in this
air-gapped environment, so nothing here asserts those tools open the
output. v0.8.3 and v0.8.4 were needed precisely because structural
validation had been passing on output two tools would have rejected.

### Document extractors — resolved in v0.8.1

`pdf.py`, `docx.py` and `ocr.py` all exist. PDF uses `pypdf`, DOCX is
stdlib `zipfile` + XML, and the OCR module is a text-layer detector that
reports what a document actually carries rather than guessing. All
extracted text passes through `redact()` at the boundary.

### `FrameworkWorker` — resolved in v0.8.0

`mesh_silos/matching/workers/framework_worker.py` defines `FrameworkWorker`,
it is wired into `DEFAULT_WORKERS`, it reads `data/intake/framework.yml`
and emits `FRAMEWORK_GUIDED`. The evidence type was removed in v0.7.5
precisely because nothing emitted it, and v0.8.0 brought the code back
rather than leaving the declaration unreachable. It emits nothing when
the framework file is absent, so an unconfigured project is unchanged.

### Determinism: resolved in v0.7.6

The semantic worker used to auto-load any GGUF on disk, so the same
command gave 23 MATCH in 4 s on one machine and 143 MATCH in ~5 min on
another. It is now opt-in: `--with-llm`, or `MESH_LLM_ENABLED=1`,
with `MESH_LLM_DISABLED=1` as a kill switch that wins. Default off —
silence is not consent.

**Corrected 2026-10-11 — the paragraph that used to sit here was stale
and false.** It claimed `weave.json`'s evidence order still varied with
the thread pool (`as_completed()` yielding in completion order). That
was the v0.8.22 defect, and it is fixed: the emission order is now
submission order, not completion order. Measured directly by running
`mesh_silos verify` twice, under `PYTHONHASHSEED=1` and `=2`, and hashing
every artefact: **11 of 12 are byte-identical, `weave.json` included.**
The twelfth, `audit.jsonl`, differs by design — it carries a wall-clock
`ts`, an ephemeral Ed25519 public key and the `prev` chain derived from
both, so a run-unique signature is the point, not a bug. The claim is
guarded in code, not merely believed:
`tests/unit/test_reproducibility.py` pins byte-equality of the ten
manifest artefacts and `tests/unit/test_hash_seed_independence.py` pins
the float fix that made it hold across hash seeds.

### `LateralWorker` is not a two-hop traversal

It used to emit an ungated `PATTERN` record with `score=0.0` for
**every** pair — 595 of 595 in a measured run — which contributed one
blanket medium and inflated the `medium_count >= 2` threshold. It now
gates on shared column shape, cutting emissions from 595 pairs to 33.

It is still not a traversal: it never walks A→B→C. The two bugs also
fed each other — the blanket medium was the algorithmic corroboration
`_semantic_promotion()` requires, so removing it dropped LLM-promoted
MATCHes from 143 to 49.

### Inference logging (§2.8) — shipped in v0.7.6

`mesh_silos/slm/inference_log.py` records each inference append-only,
hash-chained and Ed25519-signed, reusing `SignedAuditLog` rather than
inventing a second trail format. Per entry: input hash, prompt,
output, the real GGUF path and its SHA-256, verdict, confidence,
elapsed, run id, and the impact on the decision.

Personal data is redacted before it reaches the trail. `redact()` masks
emails, NIF/NIE, IBAN, SIP and Spanish mobile and landline numbers to a
stable truncated-SHA-256 pseudonym (`<redacted:nif:1c9f-9632-8944>`), so
an auditor can still count distinct identifiers without reading any. The
pseudonym is deterministic, so the same identifier masks identically
across entries.

What that claim previously overstated, and the code does not do:

* **The pattern set is narrow.** A bare `dni 12345678` is *not* matched —
  the NIF rules require a letter suffix (`12345678Z`) or a separator
  (`.`, `-`, space). Card numbers are matched but were not claimed here.
  A value that matches nothing is stored verbatim; `redact()` returns
  `(text, kinds_touched)`, and an empty `kinds_touched` is recorded
  precisely so an auditor can tell "nothing looked like PII" from
  "the scanner never ran".
* **No verbatim hash is returned to the caller.** `redact()` gives back
  the redacted string and the kinds that fired, nothing else. The only
  hash of the original text is `<withheld:residual-pii><sha256>`, and
  it exists solely in `_scrub_residual()`, a last-resort pass that
  fires only when prompt or output still match a PII pattern after
  `redact()` has run. It is not a general-purpose "preserve the
  original" mechanism, and it never fires on the normal path.

The model label was also lying: `self.model` reported a hardcoded
alias (`OpenEuroLLM-1B-Instruct`) for what is a 1.7 B model. It now
reports the file that was actually opened, and `diagnostics()` agrees
with `diagnostics()["model_path"]`.

### Encrypt-at-rest and secure deletion (§2.12)

Still not implemented, and no longer claimed. The generated compliance
documents previously *asserted* both; the correction landed in
`mesh_silos/compliance/generators.py` (`NOT_IMPLEMENTED`), which now states
plainly that nothing in MESH_SILOS encrypts silo payloads, caches or emitted
artefacts, and that erasure means deleting the artefact directory — no
shredding, no key destruction. Until it ships, encryption at rest comes
from the Controller's volume or full-disk encryption, outside MESH_SILOS.

### Cloud connectors verified against fakes — superseded by v0.8.34

This section is stale and is kept only to be corrected: it said the
three cloud drivers were "covered with mocked cursors only" and "not
installed here". As of v0.8.34 they are installed and their
DSN-to-kwargs mapping is exercised by 22 tests against the real
drivers. What remains untested is the part that needs a server — no
`connect()` has ever been issued against a warehouse, and the drivers'
*reads* are untested. See "The cloud connectors are exercised against
their real drivers" below.

### Real-world identifiers: quoted, not refused — SQLite resolved in v0.8.41

A measured end-to-end run over three real sources (the Chinook and
Northwind SQLite schemas, 1 MB and 24.7 MB, plus a public CSV) completed
cleanly. It also surfaced a real defect the synthetic fixture never
could: Northwind ships a table called `Order Details` — a space in the
name — and the SQLite connector **refused it**:

    sqlite silo 'northwind': skipping table 'Order Details' — Refusing
    table name 'Order Details'; must be alphanumeric/_

**Resolved for the SQLite connector in v0.8.41.**
`mesh_silos/connectors/sqlite_connector.py` no longer carries a
reject-list (`_validate_identifier`); it **quotes** every interpolated
identifier through `mesh_silos/fabric/identifiers.py::quote_identifier`,
the canonical helper the route exporters already used for the same
reason. A name with a space is now read; a name carrying `"` or a
`; DROP TABLE` payload becomes one inert identifier. Only a name no
quoting can express (empty, whitespace-only, a NUL byte, over the
dialect length) is still refused — as `UnsafeIdentifierError`, a
`ValueError`, so the `assets()` skip-and-log path still holds for that
narrow case.

Evidence, measured on the exact schema that exposed it: `northwind.db`
now registers **13 assets** where it registered 12, with `Order Details`
present, its columns and row count read and its values streamed. The
regression is pinned in `tests/unit/test_sqlite_untrusted_identifiers.py`
(rewritten to assert the *property* — the injected `DROP` does not run,
the hostile table is read — rather than the reject-list mechanism) and in
`tests/unit/test_connectors.py` (a spaced name is read).

**Still open, and the same fix applies.** One more copy of the
reject-and-skip pattern remains:

* `mesh_silos/connectors/sqlalchemy_connector.py::_is_safe_ident` —
**resolved in v0.8.42**: the connector now quotes through its own
dialect's `conn.dialect.identifier_preparer.quote(name)`, which knows
MySQL's backticks and MSSQL's brackets. The `_is_safe_ident` reject-list is
gone; a hostile name is read and counted instead of skipped, pinned in
`tests/unit/test_sqlalchemy_connector.py`.
* `mesh_silos/connectors/cloud.py::_safe` refuses in Snowflake/BigQuery/
Databricks `_columns_of`/`_count_of`. Quoting there is per-dialect
(Snowflake double-quote, BigQuery and Databricks backtick with their own
escape rule) and **cannot be verified in this air-gapped host** — no
warehouse exists to open the output — so it is deliberately not done
blind. This is the one remaining copy, and it is not a regression: cloud
connectors keep their pre-v0.8.41 behaviour.

### Installing `[cloud]` is very heavy — measured

`pip install mesh-silos[cloud]` (Snowflake + BigQuery + Databricks) did not
finish within **30 minutes** on this host: the three drivers pull in
`google-cloud-*`, `grpcio` and their transitive closure. This is why
`[all]` — which includes them — is the heavy extra, and why a plugin audit
that wants to install every extra needs a long window. The drivers
themselves are exercised directly by `tests/unit/test_cloud_connectors.py`,
so the connect/DNS-hang risk they carry is covered without a fresh install.
`tools/_verify_extras_matrix.py` installs and probes base / pdf / ocr / dev
and documents llm / train / cloud / all with their measured reasons.

### Performance

* **Profiling pass optimised 2026-10-11 (v0.8.45).** `signature_from_values`
counted digit/alpha/space characters with three separate
`sum(1 for c in s ...)` generator passes, which cProfile showed as
`builtins.sum` × 680 654 (~6 s) on a 750k-row weave. Now one
`Counter.update` pass over each value; measured wall on the massive
fixture **4.68 s → 2.36 s (~2×), 29 → 57 pairs/s**. The remaining profile
time is the signature itself, which is inherent.
* The LLM tie-breaker costs 3–60 s per inference on CPU with the 1.7B
  GGUF. Fine for a handful of tie-breaks, useless as a matcher.
* `llama-cpp-python` publishes no Windows wheel, so the `llm` extra
  needs CMake and a C toolchain; `pip install mesh-silos[all]` excludes it
  for that reason.

### Process-shaped limits

* The rate limiter and the logout denylist live in process memory; a
  multi-worker deployment needs shared state for both.
* The API secret defaults to a random per-process value, so every
  restart invalidates every token. Set `MESH_API_SECRET`. Since
  v0.8.39 the first secret resolution logs a one-time WARNING when this
  is the case (and `/healthz/deep` reports it as
  `checks.auth.secret_pinned`), so the condition is no longer silent —
  but the default itself is unchanged, and a single process still cannot
  share sessions with a second one.
* ~~`backend/` is distributed as a top-level package — a namespace
  collision hazard in `site-packages`.~~ **Resolved in v0.8.65**: it is
  `mesh_silos/backend/`, inside the package, and
  `tests/unit/test_no_retired_name.py` refuses the old form.

### The Art. 9 / payroll guard is a property of a *run*, not of the type

`CandidatePair.promotion` is still an evidence rule. The column-level
guard lives in `mesh_silos/matching/orchestrator.py` and attaches evidence
during `weave()`, so a pair MESH_SILOS produced cannot carry Art. 9 or
payroll columns into a promoted set — measured: zero of 191 pairs
touching six protected columns promoted.

What is **not** true is that the control is enforced by the type. A
`CandidatePair` constructed outside `weave()` — by a third party, or by
`EvidenceGraph.from_json_file` rehydrating a `weave.json` written by an
older MESH_SILOS — carries none of that evidence, promotes on its own, and
`promoted_pairs()` keeps it. Nothing downstream re-checks the column
class.

That is the right boundary for what this product is: the control holds
for the runs MESH_SILOS performs, which is what the compliance documents
describe. It is stated here and in `mesh_silos/cli.py:promoted_pairs` so it is
a decision on the record rather than a surprise. Closing it properly
means moving the column class onto `ColumnRef`, so the promotion rule
cannot be evaluated without it — a larger change than a filter.

### Reproducibility: what is byte-stable and what cannot be

Two runs of the same input now produce **11 of 12 artefacts byte for byte
identical** — including `weave.json`, `id_crosswalk.csv`,
`id_crosswalk.parquet`, `map.html`, `golden_records.csv` and
`artefacts.sha256` itself — even under two different `PYTHONHASHSEED`
values.

The twelfth, `audit.jsonl`, **cannot** be byte-reproducible and should
not be. It carries a wall-clock `ts`, an ephemeral Ed25519 `pub` key
(absent `$MESH_AUDIT_PRIVATE_KEY_PEM`), and the `prev` chain derived
from both, so every signature differs. What *is* reproducible is its
content: two runs produce 28 entries with **identical `kind` and
`payload`, in the identical order**. A signature that did not vary
would prove nothing, so this is the design working, not a gap.

Getting there took two fixes, and the first was my own wrong guess. The
emission order was `as_completed()` from the thread pool, so pairs were
written in completion order; it is now submission order, which does not
serialise the pool. The float noise was *not* the thread pool, as I
first assumed: `DistributionWorker` and `TemporalWorker` accumulate
their Jensen-Shannon divergence over a `set` of strings, and CPython
randomises `str.__hash__` per process, so the summation order varied and
float addition is not associative. `vocab` is now `sorted(...)`, which
makes the result bit-identical rather than merely close; the serialised
float rounding in `mesh_silos/core.py` remains as a second line of defence.

### Verification still owed

> **Addendum, 2026-10-11 (v0.8.50).** Much of what follows is closed; the
> narrative is kept because the reasoning is the record, but the live
> state is `docs/VERIFICATION_PLAN.md`. Closed since this section was
> written:
>
> * **`docker build` has now been executed** (Docker Desktop 29.8.2 on
>   WSL2) — exit 0, the full suite runs green *inside* the image, and the
>   image **serves the UI**: `/version` 200 (`outbound_network_blocked:
>   true`), `/healthz` 200, `/` → 200 with 11.4 KB of HTML. Doing it found
>   three real defects (API-only `CMD`, an install-ordering bug in the
>   build's own guard, and the Windows `os.replace` 500 below).
> * **The rate-limit intermittent is explained and fixed.** The 500 out of
>   `POST /api/intake/save` was `os.replace` onto `data/intake/framework.yml`
>   failing with `WinError 5` while a sync client or antivirus held the
>   file — one of the "shared paths between the fixture and `cmd_init`'s
>   intake directory" this section predicted. `_replace_with_retry`
>   retries the rename briefly. It was the OneDrive case, on exactly the
>   target user's platform.
> * **Real engines, not fakes**: Postgres 16 and MySQL 8 in containers,
>   including hostile identifiers (`Order Details`, `nómina`) on a real
>   server; real LLM inference (EuroLLM-1.7B GGUF); real OCR (Tesseract);
>   real Parquet/PDF/XLSX/JSONL. §1–§5 of the plan.
> * **Identifier fuzzing (§7)**: 700 composed hostile names through the
>   real SQLite connector, decoy table asserted intact.
> * **Reproducibility re-checked**: 11/12 artefacts byte-identical, only
>   `audit.jsonl` differs, by design.
> * **Docker is no longer in the verification path (v0.8.51).** The host
>   is uninstalling Docker Desktop, so the "the container serves the UI"
>   check moved to the artefact that actually ships.
>   `tools/_verify_wheel_install.py` now boots the **installed wheel's**
>   ASGI server and asks for `/`; the run below (wheel 1410 KB) is green
>   including `/healthz` 200 `ok`, `/version` 200 with the declared version
>   and `outbound_network_blocked: true`, and `/` → 200 with the UI.
>   `Dockerfile` / `docker-compose.yml` stay as **optional** deployment
>   conveniences, each with a header that says so; the product has no
>   container dependency to remove.
> * **GPG release signing verified (v0.8.52).** `tools/sign_release.py` was
>   driven end to end on real `mesh_silos verify` artefacts with a
>   throwaway key in a temporary keyring: detached sign, `gpg --verify` →
>   Good signature (exit 0), manifest-vs-artefact hashes all match, and a
>   tampered manifest → BAD signature (exit 1). `gpg` needed no install —
>   GnuPG 2.4.9 ships inside Git for Windows.
> * **Frontend rebuilt from source (v0.8.53).** `npm ci` + `npm run build`
>   (Next.js 16.3.5 static export) run outside OneDrive, 112 files staged,
>   `mesh_silos/backend/csp_hashes.json` regenerated, CSP green on 10 routes. The same
>   run exposed a host fact worth recording: this machine's `%TEMP%` is
>   cleaned aggressively, which deleted the gate's venv mid-run. The gate
>   now honours `MESH_VERIFY_WORKDIR` to pin its scratch dir.
> * **Concurrency proved, not assumed (v0.8.54).**
>   `tests/unit/test_concurrency_limits.py` races 32 threads on a barrier
>   through the rate limiter and the revocation denylist - both in-memory,
>   single-process by design and documented as such - and asserts the
>   invariants a lost update would break. The assertion was itself proved
>   falsifiable: a non-atomic limiter admits 32 where the atomic one admits
>   5.
> * **Weave budget formalised (v0.8.55).** `docs/PERFORMANCE.md` records
>   the method and the measured table (10k and 100k rows/silo); the ceilings
>   live in `tools/_measure_weave_budget.py`, which exits non-zero when
>   exceeded. Scaling is sub-linear and the pair count is near-constant
>   (397 -> 401 for 10x the rows), so the blocking holds.
> * **Standalone folder (v0.8.56).** `tools/build_standalone.py` builds
>   `dist/silos-standalone/` — a relocatable CPython plus every dependency
>   the product needs, with launchers. The operator runs it with no Python,
>   no pip, no Docker and no network. Measured 183 MB on disk, 77 MB
>   resident while serving. "Minimal" is enforced (the builder fails if a
>   forbidden package is present) and its self-test runs inside the folder.
> * **The bootstraps were wrong (fixed v0.8.56).** `SETUP.bat` and
>   `setup.sh`, the documented install path, installed only `pyarrow
>   pyyaml`; the core needs fastapi/uvicorn/starlette/pydantic,
>   cryptography, argon2-cffi, SQLAlchemy and openpyxl too, so following the
>   bootstrap produced an install that failed at `mesh_silos verify`. Both now
>   `pip install .` and prove it with air-gap + verify.
>
> Still owed, unchanged: the Parquet round-trip `PermissionError` (the
> refuted-mapping theory stands; still unexplained), MSSQL/Oracle
> containers, the cloud-connector quoting against a live warehouse,
> TestPyPI, GPG signing, and the frontend rebuild from source.

* **`docker build` has never been executed**, and now for a specific,
  checkable reason rather than "no Docker". Docker Desktop 4.94.0 *is*
  installed (winget, on explicit approval) and the CLI works
  (`docker --version` -> 29.8.2), but the engine will not start on this
  boot:
  * `docker info` cannot reach the daemon;
  * `Docker Desktop.exe.log` launches `com.docker.backend.exe`, which
    exits 14 seconds later with **exit 0** — a clean shutdown, not a
    crash, so nothing in the log names a fault;
  * `Get-WindowsOptionalFeature VirtualMachinePlatform` reports
    **EnablePending**: staged, not active, and it does not activate until
    Windows restarts. WSL2 itself is Enabled, with no distributions.

  So one Windows restart, or `wsl --install`, is what stands between this
  repository and a verified container build. Until then there is also no
  POSIX shell, so nothing in `Dockerfile`/`frontend/Dockerfile` has been
  run at all. What *has* been measured, because both were cheap and both
  were hiding something:
  * The build context was **5.4 GB** with no `.dockerignore` — a ~1 GB
    GGUF model, 250 MB of generated fixtures under `out/`, 100 MB of
    `node_modules` and four virtualenvs. The daemon receives all of that
    on every build whether or not it ends up in the image. Now 24.3 MB,
    a 99.6% reduction, and no path either Dockerfile copies is ignored
    (`out/_measure_docker_context.py` asserts that, since a `.dockerignore`
    that eats a source tree breaks the build in a way that looks like a
    Dockerfile bug).
  * The build previously shipped an **API-only image without complaining**
    when the host had not run `scripts/build_ui.py`, because
    `frontend/out/` is gitignored and `COPY mesh_silos/ ./mesh_silos/` therefore
    brought nothing. The silent-failure case `test_ui_packaging.py` was
    written for. `Dockerfile` now runs `python scripts/build_ui.py
    --check` between the COPY and the install; proven red without the
    staged export and green with it (`out/_prove_docker_ui_guard.py`),
    export restored and file count re-checked afterwards.

  Still unmeasured: that the image builds at all, that `uvicorn
  mesh_silos.backend.app:app` starts in it (it should — `backend/` ships in the
  wheel as a top-level package, verified, 8 entries), and that the
  air-gap claim holds inside a container rather than on this host.
* **One intermittent failure, cause not established.** During the four
  interpreter sweep on 2026-10-08, `tests/integration/test_rate_limit.py::
  TestWriteEndpointLimits::test_intake_save_is_rate_limited` failed once
  on 3.14 with an unhandled error on `POST /api/intake/save` — a 500 out
  of the endpoint, not a rate-limit assertion. The same interpreter then
  passed four consecutive full-suite runs (1322 passed each), one of
  them deliberately run while `tools/_verify_outdir_pinning.py` was
  executing `mesh_silos verify` in parallel, because concurrency with another
  repo-touching process was the obvious suspect and it did not reproduce
  under exactly that pressure.

  It has been observed once and not explained. Since then that
  interpreter has passed **five** full-suite runs (1322 passed each),
  one of them deliberately run while `tools/_verify_outdir_pinning.py`
  was executing `mesh_silos verify` in parallel — concurrency with another
  repo-touching process was the obvious suspect and it did not reproduce
  under exactly that pressure — and the last of them a full four-
  interpreter sweep in which all four reported PASS, run by the same
  harness that caught it. Five clean runs does not explain the sixth,
  so it is not filed as fixed; it is filed as not-yet-reproduced.

  The traceback was available — the 500 handler logs with
  `exc_info=exc` — but the sweep runs with `--tb=line` and its captured
  log section was not preserved, so the exception itself is gone.
  Recorded here rather than under "flaky, ignore": if it returns, run
  that module alone and then the whole integration directory, and
  **capture the log section**, which is the part that was lost. What
  would make it a product defect rather than a test-isolation one is a
  shared path between the rate-limit fixture and `cmd_init`'s intake
  directory; that has not been checked.

* **A second intermittent failure, also unexplained.**
  `tests/unit/test_outputs.py::TestParquetExport::test_round_trip` failed
  once on 3.11 during the four-interpreter sweep with a `PermissionError`,
  in a run where 3.12, 3.13 and 3.14 all passed. The assertions were not
  what failed — the `finally` block's `out.unlink()` was.

  Measured on the same commit and the same machine, after that:

  | attempt | result |
  | --- | --- |
  | the test alone | passed |
  | `tests/unit` alone | 931 passed |
  | the full suite | 1326 passed |
  | 8 further isolated runs | 8 passed, 0 failed |
  | 2 further full-suite runs (the shape that failed) | 2 passed, 0 failed |

  A plausible explanation was tested and **refuted**: the theory was that
  `pq.read_table` memory-maps the file and the `finally` unlinks while
  the returned `Table` is still referenced, which on Windows is a locked
  file. Holding the reference and deleting, with the mapping on and off,
  allowed the delete in both cases. So nothing was changed on that
  basis — a fix for a cause the measurement just rejected is worse than
  no fix, because the commit message then claims something untrue.

  **Correction, 2026-10-09: "observed once" was an overstatement.** After
  that entry was written it failed in **three consecutive
  four-interpreter sweeps**, always on 3.11, always the same test, always
  `PermissionError` from the `finally` cleanup. 3.12, 3.13 and 3.14 passed
  every time. So the earlier measurement -- 8/8 isolated and 2/2
  full-suite passes -- was real, and the conclusion drawn from it ("not
  reproduced, rate unknown") was still stated with more confidence than
  the evidence carried.

  What the full record supports is narrower and more useful: **it fails
  only in full-suite runs on 3.11, never in isolation**, which points at
  state or load rather than at the test. No cause is claimed -- the
  pyarrow memory-map theory was tested directly and refuted.

  **A discriminator, measured 2026-10-09 after the correction above.**
  Run the suite directly on the 3.11 venv --

      out\_pyenvs\py311\Scripts\python.exe -m pytest tests -v --tb=long

  -- and it passes **3 of 3**. Run it through
  `out/_verify_all_pythons.py` and it fails **3 of 3**: same test, same
  `PermissionError` from the same cleanup. Same interpreter, same
  command, same tree. The one thing the sweep does that the direct run
  does not is `pip install -e .[dev]` immediately beforehand, in every
  leg.

  **That discriminator was wrong, and is withdrawn.** It was tested on
  2026-10-09 rather than argued about:

      A. py311 -m pytest tests -q                              -> 1326 passed
      B. py311 -m pip install -e ".[dev]"; then the same suite  -> 1326 passed

  The install does not reproduce it. The reasoning behind naming it
  was that same-interpreter, same-command, same-tree left the install
  as the only candidate — but there was more than one difference, and
  only the one I had named got tested. The sweep also sets environment
  variables and captures stdout through a pipe; neither has been
  examined.

  **A third candidate was tested and refuted** (2026-10-10): stdout
  captured through a pipe, which is exactly what the sweep does. Driving
  the suite through `subprocess.run(capture_output=True)` gave
  **1326 passed, exit 0**.

  So the pipe, the install and the harness are all not it. The variable
  never controlled is **machine load**: every sweep that failed ran while
  other work was in flight on this host -- a Docker build, another suite,
  a pip install for another leg -- and every run that passed had the
  machine to itself.

  That is the best-supported reading, **not a proven one**. It fits the
  symptom, which is a `PermissionError` from an unlink inside a
  `TemporaryDirectory`, exactly what an antivirus scanner or indexer
  holding `C:\Users\josep\AppData\Local\Temp` produces. But consistent
  with is not measured, and nothing here isolated load.

  Starting point for the next reader: three explanations already ruled
  out, and the remaining candidate is environmental contention on the
  temp directory rather than a defect in `test_outputs.py`.
  **Reproduced off 3.11, 2026-10-11 — the reading holds.** It fired on
  **3.14** while a heavy ``%TEMP%`` workload was in flight (a wheel build
  and two throwaway virtualenvs), with the same
  ``PermissionError [WinError 32]`` from the ``finally: out.unlink()``,
  and passed in isolation immediately after. That is the first time the
  flake has been seen on an interpreter other than 3.11, and it is
  consistent with the "machine load / temp-directory contention"
  candidate rather than with anything about 3.11. The exporter was
  checked at the same time: ``write_crosswalk_parquet`` hands the path to
  ``pq.write_table``, which owns and closes the file, so the writer leaks
  no handle and this is not a product defect.

  The tests' *housekeeping* now retries the unlink on ``PermissionError``
  (``tests/unit/test_outputs.py::_unlink_with_retry``). No assertion
  changed: a genuine handle leak would still fail, since 40 tries over
  ~2 s outlast any antivirus scanner. This is a remedy for the measured
  cause, not for the refuted mmap theory the section above rejects.
* **`docker build` has now been executed**, and the first run found two
  defects that reading the Dockerfile could not have found.
  * `backend/` was never copied into the builder stage, so `pip install .`
    failed with `package directory 'backend' does not exist`. Fixed. The
    runtime stage does not need it, which is precisely why it looked
    correct on the page: the missing COPY was the one setuptools only
    walks when it actually builds.
  * `test_remote_dsn_is_not_mistaken_for_a_path[databricks]` **hung for
    over ten minutes** inside the image and never returned. Its
    docstring assumed no driver was installed, which is true of CI and of
    the wheel test and false of `.[all,dev]` — what the Dockerfile
    installs. With a real driver, registering a warehouse DSN resolves
    the hostname through the `socket.gethostbyname` family that
    `UNGUARDED_ENTRY_POINTS` declares uncovered; with no DNS reachable
    that blocks rather than failing. After the fix the same module takes
    **2.53 s** (87 passed, 3 skipped).

    The finding worth keeping is the shape: a missing guard turns into a
    **hang, not an error**, which is the worse outcome for an operator
    whose warehouse is simply unreachable.

    **A connect timeout was tried and did not fix it** (2026-10-10), so
    the advice this entry used to give was wrong, not merely undone. The
    parameter names were read out of the installed drivers, which
    mattered: `snowflake.connector` declares `socket_timeout` ("sets both
    socket connect and read timeout") and `databricks.sql` reads
    `_socket_timeout` from its kwargs. The obvious guess,
    `connect_timeout`, is not a parameter of either and would have raised
    on an unknown connection parameter -- breaking the connector for
    every user instead of fixing the hang.

    Both were wired through with a 30 s default and a
    `?socket_timeout=N` override, with unit tests over those pure
    functions: 23 passed. Then the real `databricks.sql.connect` ran
    against a blackholed address with `_socket_timeout=5`, and **it still
    hung** -- killed at 1500 s without returning. The driver reads the
    parameter and does not let it bound the initial connect.

    Both the wiring and the tests were reverted. The tests were the
    worse half to keep: they assert the right kwargs are *produced*,
    which is true, and say nothing about whether the driver *honours*
    them -- green tests that only prove plumbing, which is the exact
    shape this repository keeps catching.

    **CLOSED 2026-10-10, and not by either of those.** The fix is
    upstream of the driver in the only sense that matters: the *wait* is
    now bounded, in `CloudConnectorBase.__init__`, so one mechanism covers
    all three warehouse connectors. Default 30 s, `?connect_deadline=N`
    to override, and a hanging warehouse raises `WarehouseUnreachable`
    (a `TimeoutError`, so an existing `except TimeoutError` catches it)
    instead of never returning.

    A plain daemon thread, deliberately. The first attempt used
    `ThreadPoolExecutor` as a context manager, whose `shutdown(wait=True)`
    waited out the full hang *after* the timeout fired -- and whose
    `atexit` hook joins its threads, so the process would not have exited
    either. The test caught it: 120 s instead of 2. The residual cost is
    stated in the code and in the exception message: on a genuinely
    hanging driver one thread is abandoned and dies with the process.

    This entry is kept because the reasoning is what matters: the
    driver-level timeout looked right, passed its own unit tests, and
    did nothing. Eight tests now cover it in both directions --
    `tests/unit/test_cloud_connect_deadline.py`.

    Neither shipped path ever met this: neither CI nor the wheel test
    installs `[all]`, so the suite never sees a real warehouse driver.
    Only the Docker build does.

* **The local mirror verified "okay" for two days and could not be
  cloned.** `git bundle verify` answered *is okay* after every
  regeneration -- the bundle was intact every time -- and a plain
  `git clone MESH_SILOS-v0.8.38.bundle silos` warned "remote HEAD refers
  to nonexistent ref, unable to checkout", leaving an empty branch
  with no files. The bundle was created as `git bundle create <file>
  main`, which stores `refs/heads/main` and no HEAD: integrity holds,
  usability does not, and the check being run only answered the first
  question. The restore command repeated in every handoff therefore
  never worked, for the reader who would have needed it most.

  Now created with `--all`, and verified the way a stranger would use
  it rather than by running the verifier again:

      git clone MESH_SILOS-v0.8.38.bundle silos
      -> HEAD 13d20b4, 369 files
      -> python -c "import mesh_silos; print(mesh_silos.__version__)"  ->  0.8.38

  This is the packaging failure this repository already found once,
  in another shape -- the wheel carried three UI exports at once and
  every check that did not ask *is this the same thing I built?*
  said yes. The habit worth keeping is not "run the verifier" but
  **run the verifier and then use the artefact the way a stranger
  would**.

* **The wheel selector guarantees the right *name*, not the right
  *vintage*.** `out/_wheelpick.py` picks the wheel whose distribution
  name and version match `pyproject.toml`, which is what fixed the
  pre-rename wheel being analysed. It does not and cannot check that
  the wheel is *current*: `out/dist` held nine wheels, and after a
  later `next build` + `stage()` the selected `mesh_silos-0.8.38` was
  still the one built before that export.

  Caught only by `out/_check_wheel_ui_matches_staged.py`, which
  compares the wheel's contents against the staged export rather
  than counting files. That is the whole distinction: *a count
  passes just as happily when it is made of the wrong files*.
  Rebuilding restored MATCH, 112 UI files, 0 leaks.

  Not closed by a committed gate, because verifying currency means
  building a wheel, which is too slow for `tools/ci.py`. Until one
  exists, a passing artefact check means *the right artefact exists*,
  not *it was built from the current tree*.

* No screen reader was available on this host; ARIA was verified
  structurally, never by listening to it.
* **There is no hosted CI.** The GitHub Actions workflows were removed on
  request (the maintainer's account is flagged), so every gate is run by hand:
  `python tools/ci.py all` and `python tools/ci.py frontend` locally, plus
  `tools/_scan_secrets.py`, `bandit` and `pip-audit`. The consequence is real
  and stated plainly: **nothing runs automatically on push**, and the
  multi-Python unit matrix (3.11–3.14) is no longer exercised by a machine — it
  is verified on the interpreter you happen to have installed.
* **The built wheel has been inspected** — 223 entries, 1.31 MiB, all
  112 staged UI files present, zero leaks by a segment-anchored scan
  (no `.venv`, `node_modules`, `__pycache__`, `models/`, `data/`,
  `.gguf`, keys). Built through `setuptools.build_meta` on the 3.11
  interpreter rather than the `build` frontend, which is not installed
  here.

  The extracted contents import and report `mesh_silos 0.8.17` on Python
  3.11.15, 3.12.13 and the project `.venv` — with **stub modules**
  standing in for the third-party dependencies, because pip cannot
  resolve them without network. So this proves the packaging decisions
  (what is in the wheel and where), **not** that the dependency stack
  installs or that the app runs on a fresh machine.

  Still unverified: **nothing here has been run against a real warehouse or a
  real BI tool.** Everything below is about packaging, interpreters and
  wiring. `snowflake.connector.connect()` was never called against a
  server; no Power BI Desktop, Tableau, Looker, OpenMetadata, Soda or
  Great Expectations instance exists on this machine.

**Resolved in v0.8.35 — the installed product actually runs.** The wheel
is installed into an environment that shares nothing with the repo
(`.venv`, the scratch venvs, `PYTHONPATH` all absent), the source tree
is confirmed unreachable from it, and then the *console script* is
driven through the whole flow:

    mesh_silos --version            -> silos 0.8.29
    mesh_silos fixtures             -> 6 silos built
    mesh_silos inspect <uri>        -> exit 0
    mesh_silos check-air-gap        -> refused the network call
    mesh_silos init / silo add      -> project created, 1 asset
    mesh_silos weave                -> exit 0
    mesh_silos export --emit all    -> sql, dbt, cypher written
    mesh_silos verify               -> OK - 23 MATCH pair(s), 10 artefact(s) + sha256

and the web UI is present in the installed package — 112 files, an 11 KB
`index.html`, and `mesh_silos.launcher._resolve_static_dir()` resolving to it.
That last point is the one that matters: without the staging step a
`pip install` produces an API-only product, and that is not something a
listing in the wheel can tell you.

The probe needed three corrections before its result meant anything —
it ran from the repo root (so Python imported the *checkout*, not the
wheel), it looked for the UI one directory above `site-packages`, and it
used a flag `inspect` does not have. Each of those would have produced
a confident, wrong answer.

* **The dependency closure resolves against PyPI.** Resolved in
  v0.8.27, from the built wheel with `--dry-run --ignore-installed`:
  **25 packages** for a bare install, **78** for `mesh-silos[all]`, **86** for
  `mesh-silos[all,dev]` — no version conflict, and a wheel available for each
  on this platform. (The measurement predates the v0.8.62 distribution rename;
  the counts are what the wheel resolved to then, and the names are the ones
  you install today.)

  The `--ignore-installed` is load-bearing. Without it pip reports only
  what is *missing*, so a machine that already has pyarrow and PyYAML
  answers "1 package" for a package with ten hard dependencies. The
  first version of this check made exactly that mistake and read as a
  serious packaging bug until it was re-run properly. A dependency check
  that measures the machine instead of the metadata is worse than none.
* **Python 3.13 is green** (v0.8.33). `uv python install 3.13` →
  3.13.14; `pytest tests -q` → 1242 passed, 3 skipped, 2 xfailed,
  exit 0, reproduced on a second run. Every runtime dependency resolved
  a native cp313 wheel. The suite has now run on 3.11, 3.12, 3.13 and
  3.14. The classifier list had omitted 3.14 — the version it has run on
  longest — and now does not. The CI matrix carried the same blind spot
  and now runs 3.11, 3.12, 3.13 and 3.14 (v0.8.35).
* **Dependency floors admitted untested ranges** (v0.8.35).
  `pyarrow>=14.0` spanned 11 majors and `cryptography>=41.0` nine, with
  nothing between the floor and the resolved version ever exercised. The
  floors are now the versions this repo runs: pyarrow 25.0.1,
  cryptography 50.0.1, fastapi 0.141.1, starlette 1.6.0. No upper caps
  were added — the intent is to refuse untested *old* versions, not to
  freeze a resolver on one. The unit suite was run against exactly that
  set on 3.14.6.
* **The cloud connectors are exercised against their real drivers**
  (v0.8.34): snowflake-connector-python, google-cloud-bigquery,
  databricks-sql-connector and psycopg installed in a scratch venv. The
  DSN-to-kwargs mapping for all three is a pure function of a parsed
  URL, which is what makes it checkable without a warehouse, and 16
  tests do. This found a crash the mocked cursors could not:
  `snowflake://user@account/db` — database, no schema, which is what most
  operators type — raised `IndexError` before `connect()` was reached.

  Two things remain unverified and cannot be otherwise here: **no
  warehouse was ever connected to**, so no `snowflake.connector.connect()`,
  `bigquery.Client` or `databricks.sql.connect` was called against a
  server; and the drivers' *reads* are untested, only their wiring.

  Installing `snowflake-connector-python` beside pyarrow 25.0.1 emits the
  driver's own warning (`pyarrow<24` required). Not a MESH_SILOS bug and not
  fatal, but an operator installing `all` on Python 3.14 will see it.
* **`LICENSE` carried the full EUPL-1.2 text.** Resolved in v0.8.26. It
  was a 552-byte notice linking to joinup.ec.europa.eu, and EUPL-1.2
  Article 5 obliges the Licensee to include a copy of the Licence with
  every copy distributed. For a product whose premise is an air-gapped
  EU-hosted deployment, that made the governing licence unreadable
  without leaving the machine. The verbatim text is now in the file,
  cited to OJ L 128/59 (Commission Implementing Decision (EU) 2017/863)
  so a reader can verify it, with the project's own notice and the
  "not certified without an external auditor" statement kept at the end.
* The master prompt mandates Mistral-7B (SLM-1) and DeepSeek-R1
  (SLM-2). MESH_SILOS ships with a 1.7B EuroLLM instead, on the grounds
  that the mandated models are heavier than a laptop-class,
  EU-hosted deployment. That is a deliberate deviation, not a
  fulfilment, and should be decided explicitly before any
  procurement.

---

## The harness that catches mislabelled numbers is not in the repository

**Found 2026-10-15, during the v0.8.61 audit pass.** Six of the seven defects in
that release were one thing: a number on screen describing a set different from
the one a reader assumes. The check that catches them lives at
`out/_shots/verify-pages.cjs` — it drives the real app in a browser and asserts
each screen's figures against `/api/pairs`, `/api/audit` and `/api/overview`.

`out/` is in `.gitignore`, so a fresh clone cannot run it. Two consequences:

1. The check that would have caught all six is available only on this machine,
   which is the same failure mode as `verify-auth.mjs` in v0.8.60 — written,
   committed, and executed by nothing.
2. What *can* live in the repo does. The data side of every figure is asserted
   in `tests/integration/test_backend_e2e.py` and
   `tests/integration/test_zz_audit_and_time_contract.py`, and
   `frontend/scripts/verify-evidence.mjs` runs in `tools/ci.py`. What is missing
   is the browser layer that checks the *rendered label*.

**Why it was not fixed here.** It needs a browser driver.
`tools/_smoke_ui.py` deliberately avoids one (`chrome --headless --dump-dom`, no
test-runner dependency) because an air-gapped CI must not need a download — but
`--dump-dom` returns the *pre-hydration* DOM, and these numbers are
client-rendered. Getting it into the repo means either a `playwright` dev
dependency plus a browser download in CI, or making `_smoke_ui.py` wait for
hydration. Both change the CI story rather than the product, and neither was
decided here.

**Until then:** a regression in an *endpoint* fails the suite. A regression in a
*label* — a subtitle, a badge, a `hint` string — does not. That is the gap,
stated rather than implied.

## Closed in v0.8.68

**Found 2026-10-21.** Ten `RELEASE_NOTES_*.md` files had
six shapes between them and the newest was the least uniform: four had no thesis
in the title, six had no `Released:` line, two carried a bare URL that
markdownlint had already flagged. Nothing failed — the index gate saw them as
scanned, the citation gate saw no anchors in them, and the number gate never
opened them at all.

Closed, each pinned by something that fails without it:

* **One shape for the ten**, and `tests/unit/test_release_notes_shape.py` holds
  it: title with a thesis and the version from its own file name, a
  `Released: <date> · EUPL-1.2 · <url>` line as the second line, and no bare
  repository URL anywhere. Every date came from `git log`, not from an estimate.
* **The notes now have an address in both documentation gates.** The index gate
  declares them `dated` and requires them reachable from `README.md`; the number
  gate counts their quantities without comparing them — except for the note of the
  version being shipped, which is compared exactly as a living document is. That
  is the line that read `2341` while the tree collected `2365`.
* **The executables are declared out of the release** in `README.md`: `dist/` is
  ignored, nothing under it is tracked, and what a release stands behind is the
  standalone folder. A `dist/*.exe` older than the tree beside it is a local build,
  not a shipped artefact.
* **A gate now reads what a document says about the repository.**
  `tools/_verify_doc_claims.py`, pinned by its 18 tests in
  `tests/unit/test_doc_claims_gate.py`: it extracts every prose sentence that
  names `origin/main` together with a relation, compares it with `git`, and
  exempts dated documents with a reason. It runs inside `tools/ci.py docs` and in
  `make docs`. Before it, three documents could assert a remote state that had
  stopped being true and nothing in the repository could see it.
* **`pypdf` carries a floor with no known advisories.** Three CVEs were reported
  against the installed `6.20.0` — CVE-2026-113792 and CVE-2026-113793, fixed in
  `6.20.1`, and CVE-2026-113786, fixed in `6.21.1` — in the tree at `b89856b`. The
  floor is now `pypdf>=6.21.1` at all three declarations (`pyproject.toml` `pdf`,
  `dev` and `all`), with the reason written beside each, exactly as §A10-1 did for
  Pillow. Installed: **`6.21.2`**. Verified: `python tools/ci.py deps` →
  `PASS: every finding is either absent or explicitly accepted with a reason`;
  `pytest -k "pdf or extractor"` → `29 passed`; `pytest -k intake` →
  `43 passed, 1 skipped`; and the product's own extractor reads text out of a real
  PDF (`ExtractionResult(text='Hola desde pypdf 6.21.2')`). **No allowlist entry
  was added**, because `pypdf` is on the intake path — `POST /api/intake/document`
  decodes what a user uploads — so the "cannot reach this product" claim would
  have been false. The commit that carries this bullet cannot name itself; `git log
  -1 -- pyproject.toml` names it.

## Still open

* **The version is not announced until the tag is on the remote.** This is a rule
  about the tag, not a statement about today: `git ls-remote --tags origin | grep
  v0.8.68` returns a ref once announced and nothing until then, and while it
  returns nothing `git describe` in a fresh clone answers `v0.8.67-<n>-g<sha>`,
  which does not name this version. Announcing it is:

  ```
  git push origin main          # no-op if main is already current
  git push origin v0.8.68       # the version announcement
  ```

  Both are safe to run in that order at any time: the first is idempotent, and the
  second cannot leave `main` behind a tag that points past it. **Measure before
  acting:** `git rev-list --count origin/main..HEAD` and
  `git ls-remote --tags origin | grep v0.8.68`. **Criterion for closing:** the
  grep returns a ref. **Owner:** the operator (nothing in the repository can push
  on their behalf). **Where it closes:** this bullet, deleted — no other document
  needs editing, because none of them states whether it has happened.
* **`RELEASE_NOTES_0.8.69.md` will not exist until someone writes it**, and the
  number gate's tests assert that the note for the current `mesh_silos.__version__`
  is both present and compared. That is deliberate — a version should not be
  shipped without the note that describes it — but it is a coupling worth knowing:
  bump the version in the three places `_verify_publication.py` checks and the
  numbers test fails on a file that does not exist yet. **Owner:** whoever cuts
  0.8.69. **Where it closes:** `tests/unit/test_doc_numbers_gate.py`, by the file
  appearing.

## Deliberately out of scope

* Streaming use cases.
* Public-sector deployments, which would require ENS-alto.
* Payroll, unless `--allow-payroll` is passed after the audit signer
  ships.
* Telemetry of any kind — the air-gap posture forbids it.
