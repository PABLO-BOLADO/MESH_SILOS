# SILOS

**Map your reporting silos into a single crosswalk — without moving the data, and without a network connection.**

SILOS is a local-first data-governance tool for organisations whose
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

SILOS takes the opposite approach: it never moves the data. It reads
the schemas, profiles the columns, compares them, and emits a
**crosswalk** — a mapping artefact, not a copy. The silos stay where
they are, under their existing access controls, and the only new
artefact is the mapping itself.

It runs air-gapped. The tool installs a socket guard at import time
and refuses outbound connections and DNS resolution.

---

## What it produces

| Artefact | What it is |
|---|---|
| `id_crosswalk.csv` / `.parquet` | Promoted column pairs with their score and evidence |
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

Every promotion carries the evidence that produced it. Two columns
reach `MATCH` only when values actually overlap — not because they
look alike.

### Compliance scores are computed, not asserted

`silos verify` derives the four framework scores from the run: how
much of the promoted set is verified against values, how much
sensitive data was caught before promotion, and whether the signed
audit chain verifies end to end.

A run with no evidence scores low and says so. That is deliberate —
before v0.7.1 the report printed the same four numbers (0.92, 0.88,
0.81, 0.74) on every run regardless of the data, which made a
compliance report that could not fail.

---

## Install

```bash
pip install silos[all]
```

Python 3.11+. No database server, no Docker, no cloud account.

The semantic reasoner is optional. Without it SILOS runs fully, using
only algorithmic evidence:

```bash
pip install silos[llm]     # local GGUF inference, in-process
```

`llm` needs CMake and a C/C++ toolchain — `llama-cpp-python` publishes
no Windows wheel. It is excluded from `[all]` for exactly that reason.

## Quick start

```bash
silos init                                 # create a project
silos silo add "csv:/data/customers.csv" --name crm
silos silo add "sqlite:/data/bank.sqlite" --name bank
silos weave                                # match the columns
silos export                               # write the artefacts
silos map                                  # render map.html
```

Or see it work end to end on synthetic data:

```bash
silos verify
```

To start the UI — the FastAPI backend serving the built frontend on a
single port:

```bash
python -m silos.launcher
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
|---|---|---|
| `IdentifierWorker` | IDENTIFIER (strong) | both columns profile as the same strong type |
| `ValueOverlapWorker` | VALUE_OVERLAP (strong), VALUE_DISJOINT (negative) | whether the columns **share actual values** |
| `StructuralWorker` | FK_STRUCTURAL (strong) | Bloom-sketch set overlap |
| `DistributionWorker` | DISTRIBUTION | first-letter and length-bucket shape |
| `TemporalWorker` | TEMPORAL | date-range agreement |
| `EmbeddingWorker` | EMBEDDING | embedding proximity |
| `LateralWorker` | PATTERN | two-hop lateral shape |
| `SemanticWorker` | SEMANTIC | the optional local LLM |

**VALUE_OVERLAP is the one that matters.** Two columns reach `MATCH`
on it only when values actually overlap. A perfect shape match with
zero shared values is not a match.

Negative evidence vetoes. Two lookup columns listing the same ten
cities overlap perfectly by construction — that carries no
information, and SILOS refuses to promote on it.

An algorithmic pair can be nudged across the threshold by the local
LLM, but only with high confidence **and** corroboration from the
algorithm. The model never gets a vote on its own.

---

## Performance

Measured on this machine, single CPU core, no GPU:

| Dataset | Wall time | Throughput | Notes |
|---|---|---|---|
| 3 000 000 rows across 3 CSVs | 6.0 s | 503 000 rows/s | +3.1 MB RSS |
| 20 000 rows, 4 silos | 12.0 s | — | full evidence graph |
| Semantic inference (1.7B GGUF) | 3–60 s/call | — | optional tie-breaker only |

Profiling samples up to 256 values per column and caches signatures by
`silo + asset + column + mtime`, so re-running after touching one silo
re-profiles only that silo. Memory is flat in the row count — the
weave never loads a silo into memory.

---

## Security posture

* **Air-gap enforced at import.** `socket.create_connection`,
  `socket.socket.connect` and `socket.getaddrinfo` are all blocked.
  `probe()` tests the real guard, so the compliance report cannot
  report "compliant" while the control is broken.
* **Read-only.** The connectors have no write path — verified by
  recording every statement they issue. SQL identifiers derived from a
  third-party file are validated before they reach a statement.
* **RBAC** — `steward`, `engineer`, `reviewer`, `auditor`, enforced by
  a declarative matrix that is tested cell-by-cell against the running
  application and cannot drift from the documentation.
* **Token revocation** — disabling an account invalidates its live
  tokens immediately, not at expiry.
* **Rate limiting** that is not evadable by rotating
  `X-Forwarded-For`, with separate budgets for failures and volume so
  a correct login never locks you out.
* **CSP without `unsafe-inline`** — the built frontend's inline
  bootstrap is allowed by exact SHA-256 hash, not by relaxing the
  policy.

SILOS does not *enforce* read-only; it never issues a write. Add
`mode=ro` or a read-only database role as the belt to that braces.

---

## Project layout

```
silos/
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

* **Operations** (data steward) — where is my data, what got matched
* **Governance** (DPO, auditor) — can I prove compliance, who decided

---

## Development

```bash
pip install -e .[dev]
pytest                      # 510 tests
ruff check .
cd frontend && npm install && npm run build
```

After any frontend build, refresh the CSP allow-list — Next inlines
build-specific data, so stale hashes stop the app hydrating:

```bash
python tools/csp_hashes.py --out-dir frontend/out --write backend/csp_hashes.json
```

Release gates worth running before publishing:

```bash
python tools/_verify_wheel_install.py  # the installed package works
python tools/_verify_readme.py         # every documented command runs
python tools/_verify_audit_chain.py    # the signed chain is tamper-evident
python tools/_verify_csp.py            # no inline script is CSP-blocked
```

See [`docs/RUNBOOK.md`](docs/RUNBOOK.md) for deployment and
diagnostics, [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the
design, and [`CONTRIBUTING.md`](CONTRIBUTING.md) before opening a pull
request.

---

## Known limitations

Stated plainly, because you will find them anyway. The full list,
verified against the code, is in
[`docs/LOOSE_ENDS.md`](docs/LOOSE_ENDS.md).

* **The orchestrator is not yet deterministic.** The semantic worker
  auto-loads a GGUF when one exists on disk, so the same command gave
  23 MATCH in 4 s on one machine and 143 MATCH in ~13 minutes on
  another. The local LLM is a tie-breaker by design; making it an
  explicit opt-in is tracked for v0.7.6.
* `LateralWorker` is not a two-hop traversal. It emits an ungated
  medium for every pair, which inflates the `medium_count >= 2`
  threshold.
* **No inference log.** Each SLM call is not recorded with its input
  hash, prompt, output or effect on the decision.
* **No encryption at rest, and no secure deletion.** The compliance
  documents say so rather than claiming otherwise.
* **The route exporters do not exist.** `silos/fabric/` and
  `silos/extractors/` are stubs: no dbt / Cypher / Power BI output, no
  PDF / DOCX / OCR ingestion.
* **No `FrameworkWorker`.** The Knowledge Framework YAML is ingested
  but nothing consumes it.
* The cloud connectors are covered against mocked cursors; their
  drivers are not exercised here.
* The master prompt mandates Mistral-7B and DeepSeek-R1 as SLM-1 and
  SLM-2. SILOS ships a 1.7B EuroLLM instead, because the mandated
  models are heavier than a laptop-class, EU-hosted deployment. That
  is a deliberate deviation, not a fulfilment.
* The rate limiter and the logout denylist live in process memory; a
  multi-worker deployment needs shared state for both.
* `backend/` is distributed as a top-level package, which is a
  namespace collision hazard in site-packages.

## Licence

[EUPL-1.2](LICENSE).