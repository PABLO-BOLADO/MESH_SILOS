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
|---|---|---|
| `DistSignature` | `ctype`, `null_ratio`, `min`, `max`, `sample_values`, extras | It is a *claim about a column*. If it can change, nothing downstream can be trusted. |
| `Evidence` | `evidence_type`, `score`, `rationale`, `worker_id`, extras | Evidence is append-only. Mutating evidence would silently rewrite the audit history. |
| `CandidatePair` | `left`, `right`, `evidence[]`, `direction` | The unit of promotion. Its `promotion` is *derived*, never stored; `direction` is inferred from the two columns' uniqueness (or set by hand). |
| `ColumnMeta` | `asset`, `column`, `header`, `signature`, `extras` | Frozen, but `extras` is a mutable dict by design — the documented escape hatch for pre-computed artefacts (`workers/base.py:18-23`). |

**Promotion is a property, not a field.** `CandidatePair.promotion`
(`mesh_silos/core.py:362-452`) is computed from the evidence list every time it is
read. There is no `promotion="MATCH"` sitting in a JSON file that could have
been written by something else. That is the single most important structural
decision in the project: the answer cannot drift from the reasoning, because
the answer *is* the reasoning.

**Serializability.** Every one of these exposes `to_dict()`, and the evidence
graph is persisted through `write_candidates_json`
(`mesh_silos/outputs/json_export.py:11-21`). The audit log is JSON Lines with a
per-record SHA-256 chain, which is what `tools/_verify_audit_chain.py` checks.

---

## 4. The nine workers

`DEFAULT_WORKERS` is an explicit tuple (`mesh_silos/matching/workers/pipeline.py:55-65`),
re-exported from `mesh_silos/matching/workers/__init__.py` and imported one way only by
`mesh_silos/matching/orchestrator.py`.
A worker is a stateless object with two methods
(`mesh_silos/matching/workers/base.py:32-49`): `candidates(metas)` decides which
column pairs are even worth scoring, and `evidence(left, right)` emits 0..N
`Evidence` records. Workers never write to user data.

| # | Worker | Emits | Type | Fires in practice? |
|---|---|---|---|---|
| 1 | `IdentifierWorker` | `IDENTIFIER` | strong | yes |
| 2 | `DistributionWorker` | `DISTRIBUTION` | medium | yes |
| 3 | `TemporalWorker` | `TEMPORAL` | medium | yes |
| 4 | `LateralWorker` | `PATTERN` | medium | yes (see §8.1) |
| 5 | `StructuralWorker` | `FK_STRUCTURAL` | strong | yes — **21 records** measured; §8.2 is stale |
| 6 | `EmbeddingWorker` | `EMBEDDING` | medium | **no — inert and out of `DEFAULT_WORKERS` since 0.8.36** (§8.3) |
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

> **Caveat, verified:** a sample of raw shared values is written into the
> evidence `extras["examples"]` (`mesh_silos/matching/workers/value_overlap_worker.py:272`)
> and therefore into `weave.json`. On a synthetic fixture that is harmless; on
> a real estate it puts real personal data into the artefact you hand to an
> auditor. See §8.6.

---

## 5. Promotion

`mesh_silos/core.py:362-452`. Evaluated in strict precedence order:

| Result | Condition |
|---|---|
| `EXCLUDED` | any `EXCLUSION` evidence (payroll) |
| `REDUCED` | any `SPECIAL` evidence (GDPR Art. 9) |
| `MATCH` | has strong evidence **and not vetoed** |
| `CANDIDATE_LIKELY` | ≥ 2 medium evidence **and not vetoed**, or the LLM tie-breaker fires (§5.1) |
| `NO` | everything else |

**Exclusion beats everything.** A payroll column can never reach `MATCH`, no
matter how strong the structural evidence (`core.py:376-379`). The compliance
officer must never be handed a payroll column as a match.

**The veto.** `CandidatePair._vetoed` (`core.py:397-406`) is true when any
`NEGATIVE_EVIDENCE` record is present. It blocks `MATCH` and
`CANDIDATE_LIKELY` outright. The docstring claims negative evidence "never
*downgrades* an existing strong-evidence match" — that sentence is stale
(`core.py:365-370`); the code below it does exactly the opposite, and the
downgrade is the intended behaviour. The comment has not caught up with the
0.6.0 fix.

### 5.1 The LLM tie-breaker cannot run the show

`_semantic_promotion()` (`core.py:408-452`) lets a high-confidence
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
|---|---|---|
| `GET /healthz` | none | returns `"ok"` (`app.py:1100-1102`); liveness only |
| `GET /healthz/deep` | `Principal` | file existence, model path, out-dir writability (`app.py:1105-1110`) |
| `GET /metrics` | **none, deliberately** | "No auth (so a scraper can read it without managing tokens)" (`app.py:1113-1121`) |
| `GET /version` | **none, deliberately** | the launcher polls it before the frontend is up; "monitoring needs a route that answers before login" (`app.py:1124-1139`) |
| `GET /air-gap` | — | reports what the guard *is*, not what an env var was set to |

`/version` is public, so its payload is deliberately minimal — build number and
egress posture only. It used to publish `python` (an exact patch version, i.e.
a CVE-targeting hint) and `platform`; that was finding F7 in v0.6.3.

**Under `/api/*` — the business API**, which is auth-protected and path-tagged
for the OpenAPI schema (`app.py:686-706`). `/docs` and `/redoc` are disabled;
the schema is served from `/api/openapi.json` (`app.py:1589`).

So: infrastructure that must answer *before* login lives at the root; everything
that touches business data lives under `/api` and behind `get_principal`. Only
one path is exempt from the auth flow, `/api/auth/token` (`app.py:599`).

---

## 7. The air-gap

`mesh_silos/security/air_gap.py`. `install_air_gap_guard()` patches **four**
CPython-level callables to raise `AirGapViolation`:

- `socket.create_connection`
- `socket.getaddrinfo`
- `socket.socket.connect`
- `socket.socket.connect_ex`

It is installed at **import time, before any other MESH_SILOS import**
(`backend/app.py:92-95`). That ordering is why `mesh_silos/cli.py` carries an `E402`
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
`$MESH_ALLOW_NETWORK` was set to (`app.py:1137-1143`).

**What this does not seal.** The guard operates at the CPython socket API. Code
that does not go through it — a C extension, a subprocess, a vendored library
with its own networking — is out of scope. The tests themselves run with
`MESH_ALLOW_NETWORK=1` (`scripts/run_tests.py:24`) because pyarrow and the
sqlite drivers may open sockets internally.

---

## 8. Honest technical debt

Everything in this section is verified against the current tree. It is listed
because a project that hides this is worth less than one that publishes it.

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
all pairs and inflated the `medium_count >= 2` threshold.
promotion-count improvement caused by `LateralWorker` is an artefact, not
signal.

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

### 8.3 `EmbeddingWorker` is a hash, not an embedding — and is now inert

`mesh_silos/matching/workers/embedding_worker.py` computed a 64-dimensional vector
by SHA-256 hashing each token and comparing by cosine similarity. The
docstring called it "BGE-M3 semantic similarity" and the rationale admitted the
model "ships in 0.2" — it did not; 0.2 shipped long ago. Cosine similarity of
hashed tokens approximates *string* similarity, not meaning.

**As of 0.8.36 it is worse than useless: it is out of `DEFAULT_WORKERS` and
`EmbeddingWorker().enabled` is `False`.** Measured: on a six-silo weave it
produced 24 records with median cosine `1.000000`, 2 distinct values and 23 of
them exactly 1.0 — 22 of the 24 pairs held *identical sampled value sets*,
which is `ValueOverlapWorker`'s job computed worse — and it was 1.35 s of a
2.18 s profile. `verify` went 0.574 s → 0.203 s (2.83x) with verdicts
identical. The module is kept importable as the seam for a real model, and
`tests/unit/test_embedding_worker.py` pins the inert behaviour so a relabel
cannot creep back in. `mesh_silos/core.py:162` still declares `EMBEDDING` with the
comment "inert: no worker emits this".

So: `EMBEDDING` is a declared evidence type that nothing emits. That is the
same defect shape as §8.1, and it is unresolved — `LATERAL_2HOP` was deleted
for exactly this reason in 0.7.5.

### 8.4 The golden set is still circular

The rule ("truth must not come from the pipeline") is documented in
`tools/golden_set.py:76-102`. The implementation does not follow it:
`build_golden_set` (`golden_set.py:150-183`) reads `VALUE_OVERLAP` /
`FK_STRUCTURAL` evidence, and `main()` calls it (`golden_set.py:250`).
`golden_bench.py:106` calls `derive_truth_from_evidence`, whose docstring
describes manifest-derived truth that its body (`golden_set.py:106-147`) does
not implement.

The consequence is concrete: the bench scores the pipeline against the
pipeline's own output, so **F1 is 1.0 by construction** and stays 1.0 even if
the matching logic is broken. Do not quote the shipped F1 as an accuracy
figure until this is fixed.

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

### 8.6 Evidence records contain real values

`signature_from_values` does not redact despite the field name
`mesh_silos/profilers/stats.py:41-44` — the docstring states plainly that
"email-class columns are *not* redacted here". Values then flow into evidence:

- `ValueOverlapWorker` used to put real shared values in `extras["examples"]`;
  it now publishes `extras["shared_digests"]` — truncated SHA-256 digests —
  plus counts. Measured `extras` keys on a real record: `jaccard`,
  `shared_count`, `shared_digests`, `union_count`. No `"examples"` key exists
  anywhere in `mesh_silos/matching/workers/`.
- `IdentifierWorker` used to embed a raw sample value in the free-text
  `rationale`; the rationale now ends "Values themselves are deliberately not
  quoted: an artefact carries this text to the compliance officer".

**Measured on the bundled synthetic fixture at 0.8.37: `weave.json` contains
zero email-shaped strings (`@` count = 0).** This section was written before
the leak was closed; the code now says so in its own comments
(`identifier_worker.py:58-66`: "This used to render
`signature.sample_values[0]` into the rationale ... Values themselves are
deliberately not quoted").

What the artefacts carry instead is *shape*: `VALUE_OVERLAP` publishes
`shared_digests` (16-hex-char digests, `value_overlap_worker.py`) rather than
the values, and `IDENTIFIER` publishes `left_pii`, `ctype` and
`left_value_length`. The redaction is real; the claim that `weave.json` is a
file full of your customers' email addresses is no longer true.

Note that the source comment is wrong about this: `stats.py:43-44` justifies
leaving values in the signature by arguing "the orchestrator never sees the
values downstream; the samples are only used in the UI". Both halves are
false — the orchestrator's workers read `sample_values` directly (see the
`IdentifierWorker` citation above), and `weave.json` is not the UI.

### 8.7 Two worker registries disagree — resolved in v0.7.3

`DEFAULT_WORKERS` used to be defined twice: once in
`mesh_silos/matching/orchestrator.py` with eight workers, once in
`mesh_silos/matching/workers/__init__.py` with a stale tuple of 2, exported in
`__all__`. Importing the wrong one silently ran a two-worker pipeline
that produced different matches with no error.

There is now one definition, in `mesh_silos/matching/workers/pipeline.py`, and
both names resolve to it. `workers/__init__.py:13` re-exports rather than
redefines. `workers` never imports from `matching`, so no cycle can form.

### 8.8 The orchestrator keeps only the first `Evidence` per worker

`orchestrator.py:260-265` iterates `worker.evidence(...)` and **returns on the
first record**, so a worker emitting several records per pair has the rest
dropped. No current worker does this — each has an early `return` after its
first yield — so it is latent rather than active, but it contradicts the
`Iterable[Evidence]` contract (`workers/base.py:47-49`) and will bite the first
worker that legitimately yields two.

### 8.9 `backend/` ships as a top-level package

`pyproject.toml` lists `backend` in `packages`, so installation puts a bare
`backend` package into `site-packages`. It collides with any other distribution
of the same name. The correct fix is to move it under `mesh_silos/` and update the
imports — a real code change, not a packaging tweak, which is why it is still
here.

### 8.10 The reasoner is slow, and the embedding path is a stub

The GGUF reasoner (1.7B, `llama-cpp-python`, CPU) is on the order of seconds to
tens of seconds per inference. It is off by default, capped by
`SemanticWorker._max_calls`, and — per §5.1 — cannot promote a pair on its own.
`llama-cpp-python` installs as a `py3-none-<platform>` ctypes wheel (no
compiler), so it is now part of `.[all]`; the engine can also be **baked into
the program** (`python tools/vendor_llm_engine.py`), in which case the
`llama-cpp-python` dependency is not needed at all.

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

---

## 9. Where to look

| Question | File |
|---|---|
| How a pair becomes a match | `mesh_silos/matching/orchestrator.py` |
| What counts as evidence | `mesh_silos/core.py` |
| How a column is summarised | `mesh_silos/profilers/stats.py` |
| How to add a connector | `mesh_silos/connectors/__init__.py`, `registry.py`, `base.py` |
| What is refused on the network | `mesh_silos/security/air_gap.py` |
| What the API exposes | `backend/app.py` |
| How to run and what to do when it breaks | `docs/RUNBOOK.md` |
| What is still broken | §8 above, and [docs/LOOSE_ENDS.md](LOOSE_ENDS.md) |