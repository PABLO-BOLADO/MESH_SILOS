# silomap — Loose ends

> Tasks that the master prompt implies but that are not in scope
> for Sprint 1. Anything that the next contributor might wonder
> about is logged here so we can pick it up later.

## Sprint 2

* `DistributionWorker` — match by length / prefix / first-letter
  histograms.
* `TemporalWorker` — date / datetime alignment.
* `LateralWorker` — two-hop match: A ↔ C if A ↔ B and B ↔ C.
* `StructuralWorker` — FK candidates via shared identifier
  patterns.
* `EmbeddingWorker` — BGE-M3 semantic embeddings.
* `Connector` for PostgreSQL, BigQuery, Snowflake, Databricks,
  Redshift — stubs only in 0.1.
* `pdf.py`, `docx.py`, `ocr.py` extractors.

## Sprint 3

* Knowledge Framework intake (`intake_form` CLI, `intake_chat`
  with SLM-2 stub).
* `FrameworkWorker` — consumes the Knowledge Framework YAML.
* `slm_referee_worker.py` — Mistral-7B-Instruct-v0.3 arbitrator
  for ambiguous pairs.
* Translation tables generator.
* `fine_tuner.py` placeholder.

## Sprint 4

* `routes_to_dbt.py`, `routes_to_sql.py`, `routes_to_cypher.py`.
* `routes_to_powerbi.py`, `routes_to_tableau.py`,
  `routes_to_looker.py`.
* `openmetadata_ingest.json` exporter.
* `great_expectations/expectations/*.json` exporter.
* `soda/checks.yaml` exporter.

## Sprint 5

* Next.js 15 + TypeScript + Shadcn/ui front-end.
* FastAPI + Uvicorn back-end.
* Cytoscape.js (bundled locally, no CDN).

## Sprint 6

* Audit log Ed25519 signer.
* DPIA / DPA / RGPD report generators.
* Air-gap hardening report.
* 0.1 release.

## Out of scope

* Streaming use-cases.
* Public-sector deployments (require ENS-alto).
* Payroll (the master prompt is explicit — `--allow-payroll` only
  after the audit-log signer ships).
* Telemetry of any kind.