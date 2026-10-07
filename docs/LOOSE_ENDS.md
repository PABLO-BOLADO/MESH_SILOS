# silos — Open items

> What is **not** done, as of v0.7.4. Regenerated from the code, not
> carried forward from a sprint plan: every item below was checked.
>
> Superseded entries are listed at the end so nobody re-adds them.

## Shipped since the sprint plan

For reference, the original sprint list in this file is obsolete.
Everything in Sprints 1–6 is implemented:

* all eight matching workers (`DistributionWorker`, `TemporalWorker`,
  `LateralWorker`, `StructuralWorker`, `EmbeddingWorker`, …)
* SQL and cloud connectors (Postgres/MySQL/MSSQL/Oracle via
  SQLAlchemy; Snowflake, BigQuery, Databricks)
* Knowledge Framework intake, `FrameworkWorker`, translation tables
* dbt / SQL / Cypher / Power BI / Tableau / Looker route exporters
* the Next.js front-end, the FastAPI back-end, the local Cytoscape map
* the Ed25519-signed audit log, DPIA / DPA / Annex IV generators, the
  air-gap report

---

## Not done

### Declared but never emitted

`EvidenceType` in `silos/core.py` declares two values no worker ever
produces:

* `LATERAL_2HOP` — listed in `STRONG_EVIDENCE`, so it would promote on
  its own if it ever fired. `LateralWorker` emits `PATTERN` instead.
* `FRAMEWORK_GUIDED` — the Knowledge Framework YAML is ingested and
  the intake artefacts are written, but no worker consumes the
  framework to emit this.

Both are dead weight in the promotion table. Either implement them or
remove them; leaving them suggests a capability the product does not
have.

### `FK_STRUCTURAL` can only fire by accident

`StructuralWorker` needs `extras["bloom"]` on both column metas, and
the orchestrator never computes it — the Bloom pre-pass is documented
in the orchestrator docstring but not implemented. So the only reason
`FK_STRUCTURAL` appears in any output is when a caller builds metas by
hand. It is in `STRONG_EVIDENCE`, so on a real run it is unreachable.

### Cloud connectors are verified against fakes

Snowflake, BigQuery and Databricks have no live test: their drivers are
not installed here and were judged too heavy to pull. What is covered
is identifier validation, statement construction and asset iteration
with mocked cursors. The SQLAlchemy connector *is* tested against a
real SQLite engine, including the read-only contract.

### Performance

* The LLM tie-breaker costs 3–60 s per inference on CPU with the 1.7B
  GGUF. Fine for a handful of tie-breaks, useless as a matcher.
* `llama-cpp-python` publishes no Windows wheel, so the `llm` extra
  needs CMake and a C toolchain. `pip install silos[all]` excludes it
  for that reason.

### Process-shaped limits

* The rate limiter and the logout denylist live in process memory. A
  multi-worker deployment needs shared state for both.
* The API secret defaults to a random per-process value, so every
  restart invalidates every issued token. Set `SILOS_API_SECRET`.
* `backend/` is distributed as a top-level package — a namespace
  collision hazard in `site-packages`. Moving it under `silos/` is a
  large but mechanical change.

### Verification still owed

* No screen reader was available on this host. ARIA was verified
  structurally, never by listening to it.
* The GitHub Actions workflow has never executed — it needs a Linux
  runner and the account is flagged.
* `tools/full_report.py` predates the v0.7.x work; prefer the four
  targeted verifiers (`_verify_wheel_install`, `_verify_readme`,
  `_verify_audit_chain`, `_verify_csp`).

---

## Deliberately out of scope

* Streaming use cases.
* Public-sector deployments, which would require ENS-alto.
* Payroll, unless `--allow-payroll` is passed after the audit signer
  ships.
* Telemetry of any kind — the air-gap posture forbids it.