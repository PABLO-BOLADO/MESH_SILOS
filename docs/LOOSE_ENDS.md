# silos — Open items

> What is **not** done, as of v0.7.5. Every item below was checked
> against the code; nothing here is carried forward from a plan.
>
> This file previously claimed "everything in Sprints 1–6 is
> implemented", listing dbt / Cypher / Power BI / Tableau / Looker
> route exporters and a `FrameworkWorker`. None of them existed:
> `silos/fabric/` and `silos/extractors/` contain only an
> `__init__.py`, and no `class FrameworkWorker` exists anywhere. A
> false open-items file is worse than none — it invites someone to
> rebuild what exists and to assume what does not.

## Shipped

Everything here was verified in the working tree:

* **Matching** — eight workers with real evidence
  (`IdentifierWorker`, `ValueOverlapWorker`, `DistributionWorker`,
  `TemporalWorker`, `LateralWorker`, `StructuralWorker`,
  `EmbeddingWorker`, `SemanticWorker`), the promotion rules, and
  negative evidence that vetoes.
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

### Route exporters (§9) — `silos/fabric/` is a stub

`routes_to_dbt.py`, `routes_to_sql.py`, `routes_to_cypher.py`,
`routes_to_powerbi.py`, `routes_to_tableau.py`,
`routes_to_looker.py` are all absent; the package holds a 99-byte
`__init__.py`. Likewise the OpenMetadata, Great Expectations and
Soda exporters.

### Document extractors — `silos/extractors/` is a stub

`pdf.py`, `docx.py`, `ocr.py` do not exist.

### `FrameworkWorker` (§8)

The Knowledge Framework YAML is ingested and its artefacts are
written, but no worker consumes the framework to emit
`FRAMEWORK_GUIDED` evidence. The evidence type itself was removed in
v0.7.5 rather than left declared and unreachable.

### Determinism of the orchestrator (§2.5)

Being fixed in v0.7.6: the semantic worker auto-loads a GGUF when
one exists on disk, so the same command yields 23 MATCH in 4 s on one
machine and 143 MATCH in ~13 min on another. The orchestrator must
be deterministic, with the LLM as an explicit opt-in referee.

### `LateralWorker` is not a two-hop traversal

It emits an ungated `PATTERN` record with `score=0.0` for **every**
pair — 595 of 595 in a measured run — which contributes one blanket
medium and inflates the `medium_count >= 2` threshold. It needs
gating or a real implementation.

### Inference logging (§2.8)

No append-only record of each SLM inference: no input hash, no
prompt, no output, no impact on the decision. The reported model
label is an alias rather than the GGUF actually loaded.

### Encrypt-at-rest and secure deletion (§2.12)

Not implemented. The generated compliance documents previously
*asserted* both; that is being corrected so the bundle stops
claiming safeguards it cannot evidence.

### Cloud connectors verified against fakes

Snowflake, BigQuery and Databricks are covered with mocked cursors
only; their drivers are not installed here. The SQLAlchemy connector
*is* exercised against a real SQLite engine, including the read-only
contract.

### Performance

* The LLM tie-breaker costs 3–60 s per inference on CPU with the 1.7B
  GGUF. Fine for a handful of tie-breaks, useless as a matcher.
* `llama-cpp-python` publishes no Windows wheel, so the `llm` extra
  needs CMake and a C toolchain; `pip install silos[all]` excludes it
  for that reason.

### Process-shaped limits

* The rate limiter and the logout denylist live in process memory; a
  multi-worker deployment needs shared state for both.
* The API secret defaults to a random per-process value, so every
  restart invalidates every token. Set `SILOS_API_SECRET`.
* `backend/` is distributed as a top-level package — a namespace
  collision hazard in `site-packages`.

### Verification still owed

* No screen reader was available on this host; ARIA was verified
  structurally, never by listening to it.
* The GitHub Actions workflow has never executed — it needs a Linux
  runner.
* The master prompt mandates Mistral-7B (SLM-1) and DeepSeek-R1
  (SLM-2). SILOS ships with a 1.7B EuroLLM instead, on the grounds
  that the mandated models are heavier than a laptop-class,
  EU-hosted deployment. That is a deliberate deviation, not a
  fulfilment, and should be decided explicitly before any
  procurement.

---

## Deliberately out of scope

* Streaming use cases.
* Public-sector deployments, which would require ENS-alto.
* Payroll, unless `--allow-payroll` is passed after the audit signer
  ships.
* Telemetry of any kind — the air-gap posture forbids it.