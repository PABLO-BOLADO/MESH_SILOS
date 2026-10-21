# MESH_SILOS — Architecture

Audience: a technical reader who wants to understand *why* the thing is built
this way, including the parts that are unfinished.

Every claim below cites `file:line`. If a claim here disagrees with the code,
the code is right and this document is a bug — please report it.

- **Design notes:** [docs/DESIGN.md](DESIGN.md)
- **Operations:** [docs/RUNBOOK.md](RUNBOOK.md)
- **Known-bad things, in detail:** §8 of this document.

---

## 1. The one invariant

**MESH_SILOS never moves, copies, joins or writes user data.** It reads column
*statistics* and produces a crosswalk. The database files are opened read-only
(`mesh_silos/connectors/sqlite_connector.py:40-44`), and there is no code path that
writes back to a connected source.

Everything else in the architecture exists to make that invariant defensible
rather than merely intended: the air-gap guard (§6) closes the network so the
guarantee does not depend on the connector code being careful; the evidence
graph (§3) makes every claim traceable instead of asking you to trust a score.

---

## 2. The pipeline

```
                ┌──────────────┐
                │  Connector   │  read-only, no network
                │  (sqlite /   │  → ColumnMeta(asset, column, header)
                │   csv/parquet│
                │   sql/cloud) │
                └──────┬───────┘
                       │
                       ▼
                ┌──────────────┐
                │  Profiler    │  ≤ max_rows_per_column values per column
                │  (stats.py)  │  no PII detection, no network
                └──────┬───────┘
                       │  values → DistSignature
                       │  (ctype, null_ratio, min/max, sample_values)
                       ▼
                ┌──────────────┐
                │  Signature   │  the only thing workers ever see
                │  (core.py)   │  CType is content-derived, 22 members
                │              │  (mesh_silos/core.py:27-56): EMAIL, PHONE_E164,
                │              │  NIF_ES, CIF_ES, NIF_PT, IBAN, BIC, DATETIME,
                │              │  DATE, AMOUNT, ENUM, ID_STRONG, ID_WEAK,
                │              │  NAME, ADDRESS, FREE_TEXT, BOOLEAN, NUMERIC,
                │              │  ISO_COUNTRY, ISO_CURRENCY, EIN, UNKNOWN
                └──────┬───────┘
                       │
      ┌────────────────┴─────────────────┐
      │           orchestrator.weave()   │  parallel, rule-based, deterministic
      │                                  │  per pair:
      │   candidates(metas) → which i,j  │  is worth scoring at all
      │   evidence(left, right) → 0..N   │  Evidence records
      └────────────────┬─────────────────┘
                       │
                       ▼
                ┌──────────────┐
                │ EvidenceGraph│  CandidatePair = (left, right, [Evidence], direction)
                │              │  append-only, hash-chained audit log
                └──────┬───────┘
                       │
                       ▼
                ┌──────────────┐
                │  Promotion   │  EXCLUDED > REDUCED > MATCH >
                │  (core.py)   │  CANDIDATE_LIKELY > NO      (+ veto)
                └──────┬───────┘
                       │
                       ▼
                ┌──────────────┐
                │  Artefacts   │  id_crosswalk.csv/.parquet, weave.json,
                │              │  map.html, audit.jsonl, compliance/*,
                │              │  fk_candidates.csv, golden_records.csv,
                │              │  temporal_windows.csv, artefacts.sha256
                └──────────────┘
```

Entry point: `mesh_silos/matching/orchestrator.py:weave`. CLI: `mesh_silos verify`.

The orchestrator is deliberately **rule-based and deterministic** — no LLM is
required to produce a crosswalk. The optional reasoner (§4) can only *nudge*
a decision that already has algorithmic corroboration; see §5.

---

## 3. The data model

Four record types, all in `mesh_silos/core.py`, all `@dataclass(frozen=True)`.

| Type | Holds | Why frozen |
| --- | --- | --- |
| `DistSignature` | `ctype`, `null_ratio`, `min`, `max`, `sample_values`, extras | It is a *claim about a column*. If it can change, nothing downstream can be trusted. |
| `Evidence` | `evidence_type`, `score`, `rationale`, `worker_id`, extras | Evidence is append-only. Mutating evidence would silently rewrite the audit history. |
| `CandidatePair` | `left`, `right`, `evidence[]`, `direction` | The unit of promotion. Its `promotion` is *derived*, never stored; `direction` is inferred from the two columns' uniqueness (or set by hand). |
| `ColumnMeta` | `asset`, `column`, `header`, `signature`, `extras` | Frozen, but `extras` is a mutable dict by design — the documented escape hatch for pre-computed artefacts (`workers/base.py:18-23`). |

**Promotion is a property, not a field.** `CandidatePair.promotion`
(`mesh_silos/core.py::promotion`) is computed from the evidence list every time it is
read. There is no `promotion="MATCH"` sitting in a JSON file that could have
been written by something else. That is the single most important structural
decision in the project: the answer cannot drift from the reasoning, because
the answer *is* the reasoning.

**Serializability.** Every one of these exposes `to_dict()`, and the evidence
graph is persisted through `write_candidates_json`
(`mesh_silos/outputs/json_export.py:11-21`). The audit log is JSON Lines with a
per-record SHA-256 chain, which is what `tools/_verify_audit_chain.py` checks.

### 3.1 The catalogue admits what it could not read

The connector is the boundary where a silo can fail *partly* — a table whose
`get_columns` raises, a view the account may not open, a schema the driver names
but cannot enumerate. Until v0.8.68 those failures were three
`except Exception: continue` blocks: the table left the catalogue without a
trace, and the run reported itself clean, so `12 tables` could not be
distinguished from *"there are 13 and I read 12"*.

The contract now is a pair, and it is asserted rather than described:

| field | where | says |
| --- | --- | --- |
| `unreadable` | connector diagnostics, `/api/silos/{name}/assets`, `/api/graph` | `[{schema, asset, kind, reason}]`, with `reason` as `Type: message` truncated to 200 characters |
| `unreadable_count` | every asset's `extras`, `silo_summary`, the database projection | the count only — 3 000 copies of one silo-level fact is the payload regression `/api/silos` was split to avoid |
| `enumerated` | connector diagnostics | how many the database *answered* with |

**An empty `assets()` list is never ambiguous.** Either `unreadable` names what
failed, or `enumerated > 0` proves the database was asked and answered "no
tables". Both zero together is the silent-empty case, and
`tests/unit/test_unreadable_catalogue.py` fails if it ever happens. The
assertion that matters is the pair: the readable table is **still in**
`assets()` *and* the unreadable one is in `unreadable` — a fix that reported
everything as unreadable would pass the first half and lose the product.

**DuckDB is a first-class connector, not an emulation.** `duckdb:` and
`sqlalchemy+duckdb://` both route to
`mesh_silos/connectors/duckdb_connector.py`, which reads DuckDB's own catalogue
(`duckdb_columns` and friends) instead of going through a SQLAlchemy shim. The
`duckdb-engine` dialect was removed in the same change: it qualifies schemas
(`analitica.main`, `system.information_schema`), compares them against bare
names, and emits a PostgreSQL catalogue query against `pg_catalog.pg_collation`
— a table DuckDB no longer exposes. Reading the catalogue directly is both more
accurate and one fewer dependency. `tools/_live_engines_e2e.py` reports DuckDB
as a fourth engine, and it was added with **zero code change** beyond the
connector itself.

---

## 4. The workers — eight in the pipeline, nine implemented

`DEFAULT_WORKERS` is an explicit tuple of **eight** classes
(`mesh_silos/matching/workers/pipeline.py:51-82`),
re-exported from `mesh_silos/matching/workers/__init__.py` and imported one way only by
`mesh_silos/matching/orchestrator.py`.
`EmbeddingWorker` is the ninth class in the package and is deliberately **not** in
that tuple; §8.3 records why and what replaced it. A README reader counting the
table below must get eight, which is what `tests/unit/test_readme_truth.py`
asserts, so the heading counts the pipeline and not the package.
A worker is a stateless object with two methods
(`mesh_silos/matching/workers/base.py:32-49`): `candidates(metas)` decides which
column pairs are even worth scoring, and `evidence(left, right)` emits 0..N
`Evidence` records. Workers never write to user data.

| # | Worker | Emits | Type | Fires in practice? |
| --- | --- | --- | --- | --- |
| 1 | `IdentifierWorker` | `IDENTIFIER` | strong | yes |
| 2 | `DistributionWorker` | `DISTRIBUTION` | medium | yes |
| 3 | `TemporalWorker` | `TEMPORAL` | medium | yes |
| 4 | `LateralWorker` | `PATTERN` | medium | yes (see §8.1) |
| 5 | `StructuralWorker` | `FK_STRUCTURAL` | strong | yes — the pre-pass landed in v0.7.4 and emits; §8.2 |
| 6 | `EmbeddingWorker` | `EMBEDDING` | medium | only when a backend is installed, and out of `DEFAULT_WORKERS` (§8.3) |
| 7 | `SemanticWorker` | `SEMANTIC` | medium (LLM) | only when the reasoner is enabled |
| 8 | `ValueOverlapWorker` | `VALUE_OVERLAP` / `VALUE_DISJOINT` | strong / **negative** | yes |
| 9 | `FrameworkWorker` | `FRAMEWORK_GUIDED` | strong | only when `data/intake/framework.yml` exists |

### Why `VALUE_OVERLAP` is the one that matters

It is the only worker that looks at the **actual values**. Everything else
infers from shape: a column called `customer_id` with high cardinality *looks*
like an identifier whether or not it is one.

`VALUE_OVERLAP` compares the value sets directly. If two columns contain the
same values, they are the same column — that is a fact, not an inference. It
is the only evidence that can promote a pair on its own (`core.py:163-164`
lists it in `STRONG_EVIDENCE`), and it is why v0.6.0 was titled
*"accuracy over counts"*.

Its sibling `VALUE_DISJOINT` — emitted when two categorical columns share no
values at all — is a **veto** (§5). A hospital *type* column and a hospital
*name* column have identical shape and zero shared values. Shape alone must not
promote them; the veto exists exactly so it does not.

> **Caveat (v0.7.3).** This used to write a sample of **raw** shared values into
> the evidence `extras["examples"]`, and therefore into `weave.json`. It no
> longer does: the record carries salted digests instead (`extras["shared_digests"]`,
> `mesh_silos/matching/workers/value_overlap_worker.py:296`), which let two runs
> prove they saw the same value without disclosing it. See §8.6 for the fix and
> why it matters on a real estate.

---

## 5. Promotion

`mesh_silos/core.py::promotion`. Evaluated in strict precedence order:

| Result | Condition |
| --- | --- |
| `EXCLUDED` | any `EXCLUSION` evidence (payroll) |
| `REDUCED` | any `SPECIAL` evidence (GDPR Art. 9) |
| `MATCH` | has strong evidence **and not vetoed** |
| `CANDIDATE_LIKELY` | ≥ 2 medium evidence **and not vetoed**, or the LLM tie-breaker fires (§5.1) |
| `NO` | everything else |

**Exclusion beats everything.** A payroll column can never reach `MATCH`, no
matter how strong the structural evidence (`core.py:376-379`). The compliance
officer must never be handed a payroll column as a match.

**The veto.** `CandidatePair._vetoed` (`mesh_silos/core.py::_vetoed`) is true when any
`NEGATIVE_EVIDENCE` record is present. It blocks `MATCH` and
`CANDIDATE_LIKELY` outright. The docstring claims negative evidence "never
*downgrades* an existing strong-evidence match" — that sentence is stale
(`mesh_silos/core.py::promotion`); the code below it does exactly the opposite, and the
downgrade is the intended behaviour. The comment has not caught up with the
0.6.0 fix.

### 5.1 The LLM tie-breaker cannot run the show

`_semantic_promotion()` (`mesh_silos/core.py::_semantic_promotion`) lets a high-confidence
`SEMANTIC` verdict promote an under-supported pair, **but only if at least one
non-`SEMANTIC` medium corroborates it.** A noisy model cannot promote a pair the
algorithm rejected entirely. Combined with the fact that the whole pipeline runs
with the reasoner disabled, this is why MESH_SILOS can claim to be air-gap-capable
and LLM-optional at the same time.

### 5.2 Match direction (cardinality)

Promotion says *whether* two columns match; direction says *how many rows on one
side a row on the other relates to*. It is inferred from the two columns'
profiled uniqueness — `column_is_unique` (`core.py`) is true when the profiler
counted as many distinct values as rows — and mapped by
`cardinality_from_uniqueness` to `1:1`, `1:X`, `X:1` or `X:X` (`?` is the honest
"could not measure" state, when the profiler saw no rows).

The orchestrator attaches it in one pass after every pair exists
(`EvidenceGraph.annotate_direction`, `mesh_silos/matching/orchestrator.py`),
because the workers score pairs but never see the signatures. It is a
measurement, not a verdict, so it never changes `promotion`; it travels in
`weave.json`, the API and `id_crosswalk.*`, and it can be overridden by hand
(`POST /api/pairs/direction`, signed and role-gated) when the sample misleads.

---

## 6. API surface: why `/api` is not the whole app

The split is not cosmetic — it is an auth boundary that monitoring depends on.

**At the root — infrastructure, reachable without a token:**

| Route | Auth | Why |
| --- | --- | --- |
| `GET /healthz` | none | returns `"ok"` (`app.py:2143-2145`); liveness only |
| `GET /healthz/deep` | `Principal` | file existence, model path, out-dir writability (`app.py:2150-2153`) |
| `GET /metrics` | **none, deliberately** | "No auth (so a scraper can read it without managing tokens)" (`app.py:2160-2163`) |
| `GET /version` | **none, deliberately** | the launcher polls it before the frontend is up; "monitoring needs a route that answers before login" (`app.py:2168-2169`) |
| `GET /air-gap` | — | reports what the guard *is*, not what an env var was set to |

`/version` is public, so its payload is deliberately minimal — build number and
egress posture only. It used to publish `python` (an exact patch version, i.e.
a CVE-targeting hint) and `platform`; that was finding F7 in v0.6.3.

**Under `/api/*` — the business API**, which is auth-protected and path-tagged
for the OpenAPI schema (`app.py:1084-1100`). `/openapi.json` is disabled;
the schema is served from `/api/openapi.json` (`app.py:3605-3627`).

So: infrastructure that must answer *before* login lives at the root; everything
that touches business data lives under `/api` and behind `get_principal`. Only
one path is exempt from the auth flow, `/api/auth/token` (`app.py:2189`).

### 6.1 `/api/artifacts` is an envelope because a list cannot say what is missing

The route used to return the files in `out/`. A list is the wrong shape for the
question an operator actually asks — *"is my DPIA here?"* — because an artefact
that was never produced and an artefact the route does not list are the same
thing in a list. Since v0.8.68 the payload is:

```
{ "items": [{"name": ..., "path": ..., "group": ...}],
  "produced_groups": [...], "missing_groups": [...] }
```

The groups come from `mesh_silos/outputs/artefact_set.py` — the same single
definition `export` and `verify` are held to by
`tests/integration/test_artefact_set_parity.py` — so the route cannot invent a
fourth opinion about what the product produces. It serves the produced
*directories* as well (`translation_tables/`, `compliance/`), one level deep
(`_ARTIFACT_MAX_DEPTH = 1`) and with a path-parameter converter
(`{name:path}`), which is what lets `compliance/DPIA.md` be downloaded by name.
`tests/integration/test_artifact_consumer_contract.py` pins both directions: the
payload's keys and the consumer's expectations.

---

## 7. The air-gap

`mesh_silos/security/air_gap.py`. `install_air_gap_guard()` patches **four**
CPython-level callables to raise `AirGapViolation`:

- `socket.create_connection`
- `socket.getaddrinfo`
- `socket.socket.connect`
- `socket.socket.connect_ex`

It is installed at **import time, before any other MESH_SILOS import**
(`mesh_silos/backend/app.py:92-95`). That ordering is why `mesh_silos/cli.py` carries an `E402`
lint exemption (`pyproject.toml` per-file-ignores): moving those imports above
the guard would silently defeat it, and the linter is right to complain.

**Why `probe()` has to exercise the real guard.** `probe()` does not return
`air_gap_enforced()` — it *performs a real DNS resolution against a
`.invalid` TLD and a real socket connect to a TEST-NET address, then catches
`AirGapViolation`. The distinction matters because the failure mode being
guarded against is exactly the case where the module-level flag says `ON` and
the monkeypatch was never applied — a module reload, a late import of `socket`,
or an optional dependency that captured a reference before the patch. A flag
would have reported `True` in every one of those cases. The probe is a
containment test, not a status read.

`/version` reports `air_gap_enforced()` — what the guard *is*, not what
`$MESH_ALLOW_NETWORK` was set to (`app.py:2180-2185`).

**What this does not seal.** The guard operates at the CPython socket API. Code
that does not go through it — a C extension, a subprocess, a vendored library
with its own networking — is out of scope. The tests themselves run with
`MESH_ALLOW_NETWORK=1` (`scripts/run_tests.py:59`) because pyarrow and the
sqlite drivers may open sockets internally.

---

## 8. Honest technical debt

Everything in this section is verified against the current tree, and each entry
states whether it is open or closed. It is listed because a project that hides
this is worth less than one that publishes it.

**This section was itself audited in v0.8.65, and three of its claims were
wrong** — §8.3's consequence, §8.4's "F1 is 1.0 by construction", and §8.6's
premise that the source comment was accurate. The entries below record what
verification actually found, including where the audit's own first reading was
wrong and had to be corrected: an early grep suggested `MEDIUM_EVIDENCE` had no
reader anywhere, which would have made §8.3 a tidiness point instead of a
promotion-input defect. It has readers, in `CandidatePair`, and §8.3 says so.

### 8.1 Two `EvidenceType` members were unreachable — now removed

*(Resolved in v0.7.5. Kept because the reasoning still applies.)*

`LATERAL_2HOP` and `FRAMEWORK_GUIDED` were declared in `mesh_silos/core.py`
and both listed in `STRONG_EVIDENCE` — so they *counted* as strong
evidence in promotion. No code anywhere constructed an `Evidence` with
either type, and nothing read the Knowledge Framework that
`FRAMEWORK_GUIDED` was meant to describe.

A strong evidence type that can never fire is worse than an absent
one: it inflates the promotion table, and it tells a reader the tool
does something it does not. Both were removed rather than left as
promises.

`LateralWorker` was the related problem. It claimed to emit
`LATERAL_2HOP` but yielded a `PATTERN` record with `score=0.0` for
*every* pair with no gating, which contributed one blanket medium to
all pairs and inflated the `medium_count >= 2` threshold. It now gates on
shared column shape, so any promotion it contributes is a measured
similarity rather than a constant — the blanket promotion count it used to
add was an artefact, not signal.

### 8.2 ~~`FK_STRUCTURAL` can never fire~~ — **fixed in v0.7.4**

*(Kept because the shape of the bug is worth remembering.)*
`StructuralWorker.evidence()` requires `left.extras["bloom"]` and
`right.extras["bloom"]` and returns early without them, on the strength of a
comment claiming the orchestrator pre-computed them. The orchestrator did not:
the pre-pass was never written, so the worker emitted nothing.

The pre-pass exists now — `mesh_silos/matching/orchestrator.py:136-152` sketches
identifier-like columns with real cardinality (`_BLOOM_CTYPES`,
`_BLOOM_MIN_DISTINCT = 5`) and `_attach_bloom_sketch` (`:357-384`) populates
`meta.extras["bloom"]`. **Measured on the bundled synthetic bank: 21
`FK_STRUCTURAL` records** from `structural_worker_v1`, and `fk_candidates.csv`
is no longer produced by the identifier path alone.

The lesson that still applies: a comment asserting that a collaborator
pre-computes something is not evidence that it does. Measure it.

### 8.3 `EmbeddingWorker` is a hash, not an embedding — **closed in v0.8.65**

*(Kept because the failure mode is the interesting part: a plausible-looking
implementation behind a disabled flag survived six minor versions.)*

`mesh_silos/matching/workers/embedding_worker.py` computed a 64-dimensional
vector by SHA-256 hashing each token and comparing by cosine similarity. The
docstring called it "BGE-M3 semantic similarity" and the rationale admitted the
model "ships in 0.2" — it did not; 0.2 shipped long ago. Cosine similarity of
hashed tokens approximates *string* similarity, not meaning.

0.8.36 took it out of `DEFAULT_WORKERS` and measured the damage: on a six-silo
weave it produced 24 records with median cosine `1.000000`, 2 distinct values
and 23 of them exactly 1.0 — 22 of the 24 pairs held *identical sampled value
sets*, which is `ValueOverlapWorker`'s job computed worse — and it was 1.35 s of
a 2.18 s profile. `verify` went 0.574 s → 0.203 s (2.83x) with verdicts
identical.

**But 0.8.36 suppressed the worker and left the evidence type declared**, which
is the §8.1 defect in reverse: `EMBEDDING` sat in `MEDIUM_EVIDENCE` while
`_embed_backend()` returned a hard-coded `False`, so nothing could ever emit
it, and the `enabled=` flag was `AND`ed with that `False` so it could not be
flipped either. §8.3 called this out and it stayed open, correctly, because
`LATERAL_2HOP` was deleted in 0.7.5 for exactly this reason.

The type was not decorative. `CandidatePair.medium_count` counts evidence
records whose type is in `MEDIUM_EVIDENCE`, and `medium_count >= 2` is what
yields `CANDIDATE_LIKELY`; the same set also gates whether an LLM verdict may
promote a pair alone. Note `medium_count` counts **records, not distinct
types** — so a worker that re-reports a finding another worker already made
moves pairs across a threshold without adding independent support, which is
precisely what the 23 duplicated records did.

Closed in v0.8.65, by making the path real rather than by deleting it:

- The SHA-256 embedding is **deleted, not gated**. A plausible implementation
  behind a disabled flag is one edit away from being believed again, and
  `tests/unit/test_embedding_worker.py::TestNoFalseModelClaim` asserts both
  private helpers stay gone.
- `mesh_silos/embeddings/` is no longer a "sprint 2 / BGE-M3" placeholder. It
  holds an `EmbeddingBackend` protocol and `set_backend()` / `get_backend()`.
  The worker consumes vectors; it no longer contains a scoring path of its own.
- With no backend — every shipped configuration, since no extra installs one —
  `candidates()` yields nothing and the worker costs zero. The worker stays out
  of `DEFAULT_WORKERS`: with a backend it scores *every* pair, and spending
  model time on all of them is the operator's call. Wire it as
  `DEFAULT_WORKERS + (EmbeddingWorker,)`.
- The reachable half is **tested**, including that an `EMBEDDING` record really
  does move `promotion` across the threshold. If that test is deleted, the
  evidence type has to go with it.
- No `detect_backend()` was added on purpose. Three adapters for
  `sentence_transformers`, `fastembed` and `llama_cpp` cannot be exercised on
  this machine, and shipping three unverified code paths to close an
  unreachable-code report would be the same debt in a new place.

### 8.4 The golden set was circular — **closed for the synthetic fixture in v0.8.65**

The rule ("truth must not come from the pipeline") was documented in
`tools/golden_set.py`. The implementation did not follow it: `build_golden_set`
and `derive_truth_from_evidence` read `VALUE_OVERLAP` / `FK_STRUCTURAL`
evidence, so the bench scored the pipeline against the pipeline's own output.

**This section's stated consequence was also wrong, and in the misleading
direction.** It claimed "F1 is 1.0 by construction and stays 1.0 even if the
matching logic is broken". Measured 2026-10-08 by suppressing
`ValueOverlapWorker`: `public_data` went 148 labelled pairs → 147 with F1 →
`None`, and this fixture 46 → 23 with F1 → `None`. The reference does not
survive a broken matcher; it disappears with it, which is worse than a stable
number because it looks like a result rather than the absence of one.

Closed by declaring the truth where the values are generated:

- `mesh_silos/fixtures/ground_truth.py` defines `GroundTruth`: groups of columns
  that provably hold one shared set of values, plus pairs positively known to
  differ. `mesh_silos/fixtures/synthetic_bank/build_fixture.py` declares its
  own, from the lists it writes. No matcher is consulted.
- `tools/golden_set.py::truth_from_ground_truth` labels weave pairs from that
  declaration, and `tools/golden_bench.py --truth auto` uses it whenever a
  declared truth ships for the fixture (`--truth derived` forces the old path;
  the default prints which one it used).
- Measured on the same weave: the circular path labelled 46 pairs (23 match /
  23 non-match). The declared path labels 118 (22 match / 96 non-match). F1 is
  1.0 on both, and only the second is an accuracy figure. It now also passes
  `resolve()` first and **refuses to print a score when the declaration matched
  none of the weave's columns**, rather than computing a number over an empty
  reference; it matched 24 of 24 here.
- The declaration lives in **code, not in a `golden.json` beside the silos**: a
  `.json` in that directory is itself a silo, so every scan would weave the
  answer key into the data it measures.
- Disjointness is declared as **explicit pairs, not sets of mutually-different
  columns**. The first draft used sets and its own validation refused it: the
  Spanish NIF is written to four columns, so a set-based declaration would have
  asserted that two of them differ from each other.
- `tests/unit/test_ground_truth.py` builds the fixture and reads it back,
  checking every group against the real value sets and every disjoint pair for
  a real empty intersection, and that two different groups never share values —
  because `label()` infers `non_match` from that. A hand-written truth is worth
  what its verification is worth.

**Still open:** `derive_truth_from_evidence` remains the only option for a
dataset that ships no declaration, and it is still circular. Its docstring says
so. A deployment with a real key relationship can supply one via
`load_ground_truth(path)`.

The builder's own docstring claimed "dni / nif — 4 silos overlap on national
IDs (NIF_ES ↔ NIF_PT)". That was false: `_dni_es` emits 8 digits plus a letter
and `_nif_pt` emits 9 digits, so the value sets are disjoint by construction.
The pair is now declared a non-match and pinned by a test.

### 8.5 ~~Compliance controls that cannot fail~~ — **closed in v0.7.5**

*(Kept because the failure mode is the interesting part.)*

- ~~the ENS `no_data_movement` control is a hardcoded `True`~~ — it was. It is
  now appended with `passed=False` and a "NOT ASSESSED" reason
  (`readiness.py:314-326`), because nothing in `assess()` observes whether
  silo data was copied anywhere. A control that is not assessed is excluded
  from the denominator rather than counted as a pass.
- ~~the LOPDGDD score is the same expression as the GDPR score~~ — it was
  (`_score([x for x in c if x.key.startswith("rgpd.")])`). It now scores
  `lopdgdd.*` controls (`readiness.py:333`) and the module ships
  `lopdgdd.security_measures` as explicitly not assessed, so the two
  frameworks can diverge and currently do.
- The rest of the module is honest: `_score` returns `0.0` when there are no
  assessed controls, instead of a flattering default, and filters on
  `c.assessed` so an unmeasured control can never count as a pass.

### 8.6 Evidence records contain real values — **closed; one comment was not**

`signature_from_values` does not redact, and the field is named for what it
holds. Values flow into evidence, and the leak that used to carry them out is
closed:

- `ValueOverlapWorker` used to put real shared values in `extras["examples"]`;
  it now publishes `extras["shared_digests"]` — truncated SHA-256 digests —
  plus counts. Measured `extras` keys on a real record: `jaccard`,
  `shared_count`, `shared_digests`, `union_count`. No `"examples"` key exists
  anywhere in `mesh_silos/matching/workers/`.
- `IdentifierWorker` used to embed a raw sample value in the free-text
  `rationale`; the rationale now ends "Values themselves are deliberately not
  quoted: an artefact carries this text to the compliance officer".

**Measured on the bundled synthetic fixture: `weave.json` contains zero
email-shaped strings (`@` count = 0).** What the artefacts carry instead is
*shape*: `VALUE_OVERLAP` publishes `shared_digests` rather than the values, and
`IDENTIFIER` publishes `left_pii`, `ctype` and `left_value_length`.

**What was still wrong, and is fixed in v0.8.65, was the comment explaining the
design.** `mesh_silos/profilers/stats.py` said the values were "not redacted
here because the orchestrator never sees the values downstream; the samples are
only used in the UI". Both halves are false — four workers read
`sample_values` directly, and `weave.json` is not the UI — and a reader
checking the claim against the code would have found prose where the mechanism
was supposed to be. It now states the true position: the values are in the
signature by design because pseudonymising them breaks the overlap, histogram,
month-bucket and Bloom workers *silently* (the Jaccard is unchanged while the
histogram becomes hex noise and the month buckets empty out), they are
in-process only, and no artefact serialises them.

Three more claims of the same family were stale and are corrected too: the P0
note in `stats.py` still asked for a rename to `sample_values` that had already
landed; `profilers/cache.py` described the field as "a field name that claims it
was redacted", which the rename made untrue; and `profilers/streaming.py`
("Sample kept for UI display") plus `slm/inference_log.py` ("the name is
aspirational") repeated the same error.

The cache's cleartext exposure is **still open and now stated without a false
hedge**: `DistSignature.to_dict()` copies the values verbatim, so a populated
cache file is a file of personal data. It is not reachable from the shipped CLI
because `OrchestratorConfig.cache_path` defaults to `None` and the orchestrator
also requires `use_cache`.

### 8.7 Two worker registries disagree — resolved in v0.7.3

`DEFAULT_WORKERS` used to be defined twice: once in
`mesh_silos/matching/orchestrator.py` with eight workers, once in
`mesh_silos/matching/workers/__init__.py` with a stale tuple of 2, exported in
`__all__`. Importing the wrong one silently ran a two-worker pipeline
that produced different matches with no error.

There is now one definition, in `mesh_silos/matching/workers/pipeline.py`, and
both names resolve to it. `workers/__init__.py:13` re-exports rather than
redefines. `workers` never imports from `matching`, so no cycle can form.

### 8.8 The orchestrator keeps only the first `Evidence` per worker — **closed**

*(Fixed in v0.7.5; the dead function it replaced survived until v0.8.65.)*

The old `_score_pair` iterated `worker.evidence(...)` and **returned on the
first record**, so a worker emitting several records per pair had the rest
dropped. `_score_all` and `_score_batch` now keep every record.

What kept this section reading as open is that `_score_pair` was **not
removed**: it stayed in `mesh_silos/matching/orchestrator.py` for four versions
as dead code — defined, never called, reachable from nothing. A helper that
answers a question nobody asks reads like the implementation. It is deleted in
v0.8.65, with the docstring recording why reachability is the point.

### 8.9 `backend/` ships as a top-level package — **closed in v0.8.65**

`pyproject.toml` listed `backend` in `packages`, so installation put a bare
`backend` package into `site-packages`, where it collides with any other
distribution of the same name. The comment next to it admitted the hazard and
said the fix was a code change, not a packaging tweak.

Done: the package is now `mesh_silos/backend/`, registered as
`mesh_silos.backend` in `packages` and as `"mesh_silos.backend"` in
`package-data` for `csp_hashes.json`. It needed no rewrite of its own imports —
the modules already used relative imports internally and `mesh_silos.*` for the
library.

Updated alongside: `mesh_silos/launcher.py` and `mesh_silos/serve.py` (the
uvicorn target is now `mesh_silos.backend.app:app`), `mesh_silos.spec`
(hiddenimports), `Dockerfile`, `docker-compose.yml`, `MANIFEST.in`,
`.coveragerc`, `Makefile`, `tools/audit.py`, `tools/build_standalone.py`,
`tools/_verify_wheel_install.py`, `scripts/build_ui.py`, the CSP hash paths, the
frontend strings that name the API, and ~20 test modules.

Two things worth recording from the move:

- The historical record was **not** rewritten. `CHANGELOG.md` and the
  `RELEASE_NOTES_0.*.md` files still say `backend/app.py`, because that is where
  the file was at the time; editing them would have falsified the log to make a
  grep look tidy.
- `tools/audit.py` had listed the retired package name `silos` for
  `__import__`, which always raises. A permanently-failing entry made the whole
  import check look like known noise. Removed, and `_verify_wheel_install.py`
  now asserts that **no** top-level `backend` package is installed, so a stale
  `packages` entry cannot silently reinstate the collision.

**Not verified here:** the Docker image build, the PyInstaller standalone build
and the isolated wheel-install path all exercise this rename and none of them
ran — this environment has no Docker daemon. The string updates in the
`Dockerfile`, `docker-compose.yml` and `mesh_silos.spec` are mechanical and
reviewed, but they are **edited, not executed**. Everything the test suite can
reach does pass: 1675 passed, 20 skipped, 2 xfailed, plus the CSP, UI-smoke,
secret-scan, bandit and frontend gates.

### 8.10 The reasoner is slow — **the embedding half is closed**

The GGUF reasoner (1.7B, `llama-cpp-python`, CPU) is on the order of seconds to
tens of seconds per inference. It is off by default, capped by
`SemanticWorker._max_calls`, and — per §5.1 — cannot promote a pair on its own.
`llama-cpp-python` installs as a `py3-none-<platform>` ctypes wheel (no
compiler), so it is part of `.[all]`; the engine can also be **baked into the
program** (`python tools/vendor_llm_engine.py`), in which case the
`llama-cpp-python` dependency is not needed at all. The slowness stands and is
inherent to the model size; §8.3 covers the embedding path that this section
used to call a stub.

### 8.11 Cloud connectors are tested only against fakes

Snowflake, BigQuery and Databricks are exercised with recording fake cursors
that capture the emitted SQL (`tests/unit/test_cloud_connectors.py:1-55`). This
proves the SQL is well-formed and that hostile table names are skipped; it does
**not** prove the connectors work against a real warehouse. The drivers were
not installed and not exercised. Treat cloud support as *implemented, not
verified*.

### 8.12 A stale release gate — closed

`tools/_verify_wheel_install.py` asserted the string `"0.7"` appeared in the
wheel's `--version` output. That is a hardcoded version prefix: it passed on
0.7 and could not pass again. Same class of bug as the old
`test_version_matches_cli_output`.

It did fail, on 0.8.38, the first time anybody ran the script. The check now
reads the expected version out of `mesh_silos/__init__.py` by regex — not by
importing it, since importing would put the checkout on `sys.path` and the
whole point of that script is that nothing comes from the repo except the
wheel. Re-verified: `THE INSTALLED PACKAGE WORKS`, all ten checks green.

### 8.13 `cmd_init` overwrites `README.md` — closed in v0.7.3

`mesh_silos/cli.py` used to write `README.md` unconditionally into `Path.cwd()`, and
`tests/integration/test_cli.py` ran `mesh_silos init` with the repository as the
working directory, so a plain `pytest` silently replaced a 10 KB README with a
two-line stub — repeatedly.

Fixed: a pre-existing README is kept and reported, and the test no longer runs
`init` against the checkout. Re-verified by hashing `README.md` before and
after `pytest tests/integration/test_cli.py`: unchanged.

This is recorded because it explains part of the documentation drift found in
this release — the README had been replaced by a stub more than once, and
restored from git each time.

### 8.14 Test-isolation flake in the F7 exposure suite — does not reproduce

`tests/integration/test_f7_exposure.py::TestOpenApiIsNotPublic` used to fail in
a full run (3 failures, `StaticFiles directory ... does not exist`) and pass on
its own.

It passes now, both alone and in full-suite runs on all four interpreters, so
whatever removed the temporary static-files directory no longer does. Kept as a
note rather than deleted: if it returns, this is where it was seen first.

### 8.15 `export` and `verify` wrote different artefact sets — **closed in v0.8.66**

*(Found while auditing this section, not listed in it. Kept because the false
claim is the instructive part.)*

`cmd_export`'s docstring said: "*Running `export` then `inspect` gave you a
different artefact set than `verify` ... Both paths now render the same set from
the same source.*" The first half was true; the second was not, and had not been
since v0.7.1.

| | artefacts written |
| --- | --- |
| `mesh_silos verify` | 16 (10 top-level + `audit.jsonl` + `compliance/` × 5 + `fixtures/`) |
| `mesh_silos export` | 10 |

The six-file gap was the **compliance bundle** — DPIA, DPA, EU AI Act Annex IV,
ENS readiness — plus the checksum manifest. Nothing tested the claim, so it
survived seven versions.

**Why that gap mattered more than a missing file usually does.** `verify` is the
one command that ignores the operator's silos: it builds the bundled synthetic
bank and weaves that. So the only way to obtain a DPIA was to run it against a
fixture, and *no command produced one about the data the operator had actually
registered*. For a product whose headline output is a DPIA, that is the
difference between a demo and the thing. Contracting parties appear in a DPA;
endpoints in an Annex IV.

Closed by giving the set one definition, `mesh_silos/outputs/artefact_set.py`,
which both commands call, plus `tests/integration/test_artefact_set_parity.py`
running both commands as subprocesses and comparing what lands on disk. The test
is the fix — the two calls are only the instance. The parts that legitimately
differ are declared as data (`VERIFY_ONLY`), and the test asserts the difference
equals the declaration rather than trusting it.

**Three further defects fell out of the same audit**, all now fixed:

1. **The DPIA reported withheld pairs as structural zeros.** The generators
   count `EXCLUDED` and `REDUCED` promotions in the list they are handed, and
   both commands handed them the *promoted* subset — from which those two are
   excluded by definition. So a DPIA printed `EXCLUDED=0` and "0 pair(s)
   excluded this run" while a payroll column had been detected and withheld, in
   the register whose premise is that every number it prints is measured. Both
   callers now pass the full list. Checked before changing: the generators read
   only promotion counts and `ref.silo` names off the pairs — no `.column`
   access appears anywhere in `generators.py` — so the P0 Art. 9 rule (a REDUCED
   pair's column *header* is the sensitive signal, and no header is emitted) is
   not weakened.
2. **The identity fields were not settable.** The DPA shipped
   `Controller: __TODO__: controller name` and the DPIA shipped
   `Project: default`, and no flag existed for either. `Project: default` is the
   same defect wearing a friendlier face: a reader cannot tell "a project called
   default" from "no name was supplied". Both are markers now, documented in
   `mesh_silos/compliance/identity.py` with the reasoning, and settable with
   `--controller` / `--processor` / `--project-name`.
3. **The manifest could not have covered the bundle anyway.** The first draft of
   this fix hashed the compliance documents, and the manifest then differed on
   every run — self-defeating, since proving the set is unchanged is its entire
   purpose. The rule (audit log and compliance bundle embed a generation
   timestamp and are therefore never hashed) existed only in
   `tests/unit/test_reproducibility.py`. It is now `NOT_HASHED` /
   `NOT_IN_MANIFEST` in the product code, because a rule only a test knows is a
   rule the next person writing code instead of tests will break.

Also removed while re-anchoring: `("artefact_manifest", "mesh_silos/cli.py",
865) -> "sha_path"` in `tools/_gen_citation_table.py` was an override whose key
no longer matched any citation while the claim cited 1011/1038 — so it never
applied, and the anchors had drifted to `total` and `present` inside
`cmd_uninstall`, variables that name nothing about a manifest. They now point at
`required = [` and `write_checksum_manifest(...)`. An override that is silently
unused reads as a hand-checked anchor; there is none needed now.

---

## 9. Where to look

| Question | File |
| --- | --- |
| How a pair becomes a match | `mesh_silos/matching/orchestrator.py` |
| What counts as evidence | `mesh_silos/core.py` |
| How a column is summarised | `mesh_silos/profilers/stats.py` |
| How to add a connector | `mesh_silos/connectors/__init__.py`, `registry.py`, `base.py` |
| What is refused on the network | `mesh_silos/security/air_gap.py` |
| What the API exposes | `mesh_silos/backend/app.py` |
| How to run and what to do when it breaks | `docs/RUNBOOK.md` |
| What is still broken | §8 above, and [docs/LOOSE_ENDS.md](LOOSE_ENDS.md) |
