# MESH_SILOS — Itinerary

> **Historical.** This is the original sprint plan. "This release" meant 0.1;
> the tree is at 0.8.37 and most of the later sprints shipped under other
> names. Read it as a record of intent, not as a description of the project.
> Two notes where it is actively misleading: `EmbeddingWorker` was
> suppressed in 0.8.36 and, as of 0.8.65, emits only when you install an
> embedding backend yourself, and the air-gap guard no longer
> works by replacing `socket.socket`.

## Sprint 1 (this release)

* Repo scaffold: pyproject, Makefile, CLI, 6-silo synthetic bank
  fixture.
* Connectors: SQLite (read-only), CSV, JSON, Parquet.
* Profilers: content-derived `CType`, `DistSignature`,
  PII / GDPR Art. 9 detection.
* `IdentifierWorker`: the only worker in 0.1.
* Orchestrator: naive parallel orchestrator with evidence graph.
* Outputs: CSV / Parquet / JSON exporters.
* `map.html`: self-contained interactive SVG.
* Audit log: signed SHA-256 chain (Ed25519 signer in 0.2).
* Air-gap probe: installed at import time. (As shipped it patches
  `socket.create_connection`, `socket.socket.connect`, `connect_ex`,
  `getaddrinfo` and `sendto` — not `socket.socket` wholesale.)
* Tests: 90 stdlib + integration tests. (0.8.37 measures 928 unit +
  389 integration under pytest; 1317 via `scripts/run_tests.py`.)

## Sprint 2

* `DistributionWorker`, `TemporalWorker`, `LateralWorker`,
  `StructuralWorker`, `SemanticWorker` (opt-in local GGUF).
* Connectors for PostgreSQL, BigQuery, Snowflake, Databricks.
* PDF / DOCX / OCR extractors.
* Audit log Ed25519 signer.

## Sprint 3

* Knowledge Framework intake (CLI + SLM-2 chat stub).
* `FrameworkWorker`.
* `slm_referee_worker.py` (Mistral-7B-Instruct-v0.3).
* Translation table generator.
* `fine_tuner.py`.

## Sprint 4

* `routes_to_dbt.py`, `routes_to_sql.py`, `routes_to_cypher.py`.
* Power BI / Tableau / Looker exporters.
* Great Expectations / Soda / OpenMetadata exporters.

## Sprint 5

* Next.js 15 + TypeScript + Shadcn/ui front-end.
* FastAPI + Uvicorn back-end.
* Bundled Cytoscape.js (no CDN).

## Sprint 6

* Audit log UI.
* Compliance dashboard.
* DPIA / DPA / RGPD generators.
* Air-gap hardening report.
* **Release 0.1.**

## Out of scope (be honest)

* ETL, datalake, data warehouse, SaaS.
* Classic MDM. We produce the *artefacts* an MDM consumes; we do
  not provide the 30-person steward-team workflow.
* Streaming.
* Search engine for unstructured data.
* Data-quality monitoring 24/7.
* AI agent.
