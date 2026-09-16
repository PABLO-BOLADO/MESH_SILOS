# Changelog

All notable changes to silos are documented here. The format is
based on [Keep a Changelog](https://keepachangelog.com/) and the
project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.0] — Sprint 1

### Added

* Repo structure: `pyproject.toml`, `Makefile`, `README`, `LICENSE`
  (EUPL-1.2), `CHANGELOG`, `SECURITY`, `docs/MASTER_PROMPT.md`.
* `silos` package with full module layout for Sprint 1-6.
* **Connectors** (read-only):
  * `silos.connectors.sqlite_connector` — SQLite, `mode=ro`.
  * `silos.connectors.csv_connector` — CSV (dialect-sniffing).
  * `silos.connectors.json_connector` — JSON records (list[dict]
    or `{"records": [...]}`), NDJSON fallback.
  * `silos.connectors.parquet_connector` — Parquet via pyarrow.
* **Profilers**:
  * `silos.profilers.schema` — content-derived `CType`.
  * `silos.profilers.stats` — `DistSignature`.
  * `silos.profilers.pii` — PII / GDPR Art. 9 detection.
* **Matching**:
  * `silos.matching.workers.IdentifierWorker`.
  * `silos.matching.orchestrator.weave` — naive parallel
    orchestrator with thread pool.
  * `silos.matching.evidence_graph.EvidenceGraph`.
* **Outputs**:
  * `silos.outputs.csv_export` — promoted crosswalk as CSV.
  * `silos.outputs.parquet_export` — promoted crosswalk as
    Parquet.
  * `silos.outputs.json_export` — full evidence graph as JSON.
* **Viz**: `silos.viz.map_html.write_map_html` — self-contained
  interactive SVG, no JS, no CDN.
* **Compliance**: `silos.compliance.audit_log.AuditLog` —
  append-only signed (SHA-256 chain) audit log.
* **Security**: `silos.security.air_gap.probe` and the
  module-level socket guard injected by `silos.cli`.
* **CLI**: `silos {init, silo add, inspect, weave, export, map,
  demos, fixtures, check-air-gap, verify}`.
* **Synthetic bank fixture**: 6 silos, deterministic, 60 fictional
  customers across ES + PT, ≥ 6 content-derived MATCH pairs.
* **Tests**: 90 stdlib + integration tests (no pytest required).
* **Verify pipeline** (`silos verify`): fixtures + weave +
  export + map + SHA-256 chain-of-custody.

### Known limitations

* Single worker (`IdentifierWorker`) — distribution / temporal /
  lateral / structural / framework workers are Sprint 2.
* No SLM runtime (Sprint 3).
* No web UI (Sprint 5).
* Audit log uses SHA-256 chain; Ed25519 signature ships in 0.2.
* Air-gap detection relies on Python's `socket` module; native
  sockets outside the interpreter are not blocked.