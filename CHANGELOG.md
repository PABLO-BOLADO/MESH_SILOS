# Changelog

All notable changes to silomap are documented here. The format is
based on [Keep a Changelog](https://keepachangelog.com/) and the
project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.0] — Sprint 1

### Added

* Repo structure: `pyproject.toml`, `Makefile`, `README`, `LICENSE`
  (EUPL-1.2), `CHANGELOG`, `SECURITY`, `docs/MASTER_PROMPT.md`.
* `silomap` package with full module layout for Sprint 1-6.
* **Connectors** (read-only):
  * `silomap.connectors.sqlite_connector` — SQLite, `mode=ro`.
  * `silomap.connectors.csv_connector` — CSV (dialect-sniffing).
  * `silomap.connectors.json_connector` — JSON records (list[dict]
    or `{"records": [...]}`), NDJSON fallback.
  * `silomap.connectors.parquet_connector` — Parquet via pyarrow.
* **Profilers**:
  * `silomap.profilers.schema` — content-derived `CType`.
  * `silomap.profilers.stats` — `DistSignature`.
  * `silomap.profilers.pii` — PII / GDPR Art. 9 detection.
* **Matching**:
  * `silomap.matching.workers.IdentifierWorker`.
  * `silomap.matching.orchestrator.weave` — naive parallel
    orchestrator with thread pool.
  * `silomap.matching.evidence_graph.EvidenceGraph`.
* **Outputs**:
  * `silomap.outputs.csv_export` — promoted crosswalk as CSV.
  * `silomap.outputs.parquet_export` — promoted crosswalk as
    Parquet.
  * `silomap.outputs.json_export` — full evidence graph as JSON.
* **Viz**: `silomap.viz.map_html.write_map_html` — self-contained
  interactive SVG, no JS, no CDN.
* **Compliance**: `silomap.compliance.audit_log.AuditLog` —
  append-only signed (SHA-256 chain) audit log.
* **Security**: `silomap.security.air_gap.probe` and the
  module-level socket guard injected by `silomap.cli`.
* **CLI**: `silomap {init, silo add, inspect, weave, export, map,
  demos, fixtures, check-air-gap, verify}`.
* **Synthetic bank fixture**: 6 silos, deterministic, 60 fictional
  customers across ES + PT, ≥ 6 content-derived MATCH pairs.
* **Tests**: 90 stdlib + integration tests (no pytest required).
* **Verify pipeline** (`silomap verify`): fixtures + weave +
  export + map + SHA-256 chain-of-custody.

### Known limitations

* Single worker (`IdentifierWorker`) — distribution / temporal /
  lateral / structural / framework workers are Sprint 2.
* No SLM runtime (Sprint 3).
* No web UI (Sprint 5).
* Audit log uses SHA-256 chain; Ed25519 signature ships in 0.2.
* Air-gap detection relies on Python's `socket` module; native
  sockets outside the interpreter are not blocked.