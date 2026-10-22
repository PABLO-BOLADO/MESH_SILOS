# MESH_SILOS 0.1.0 — first public alpha

Released: 2026-09-16 · EUPL-1.2 · <https://github.com/PABLO-BOLADO/MESH_SILOS>

> **EUPL-1.2** · `pip install silos` · zero outbound network calls · 164 tests · 89% coverage.

Sprint 0.1 turns the original `MASTER_PROMPT.md` brief into a
shippable CLI + thin web UI. Read the source, run the fixtures, audit
the artefacts — every claim in this release notes has a test or a
sha256 manifest behind it.

## What it does

`mesh_silos` is a **local-first** toolkit that builds crosswalks, golden
records and code tables **without ever moving the underlying data**.
You point it at your existing silos (SQLite, CSV, JSON, Parquet, or
optional Postgres / MySQL / MS SQL / Oracle / Snowflake / BigQuery /
Databricks), and it produces deterministic, signed artefacts under
`./out/`:

```
id_crosswalk.csv          id_crosswalk.parquet        map.html
weave.json                 golden_records.csv            fk_candidates.csv
temporal_windows.csv       translation_tables/*          validation_rules.yaml
executive_summary.html     compliance_readiness.html
compliance/{DPIA.md, DPA.md, annex_iv.{md,json}, ens_readiness.md}
artefacts.sha256
```

## What's in the box

### Sprint 1 (already shipped earlier)

- 4 read-only connectors (SQLite / CSV / JSON / Parquet)
- Schema + stats + PII profilers
- IdentifierWorker (regex + Bloom + JSD), evidence graph, CSV/Parquet/JSON
  exporters
- Self-contained SVG `map.html`
- SHA-256 chain-of-custody on the audit log
- Air-gap guard (`socket.create_connection` patched by default)
- Synthetic bank fixture (6 silos · 60 fictional customers · deterministic
  seed `20260116`)
- 90 stdlib tests + `scripts/run_tests.py`

### Sprint 2 (this release)

- **Streaming profiler** — `signature_from_iterable()` over unbounded
  iterables, Algorithm R reservoir sampler, `(mtime_ns, sha256)`-keyed
  SQLite signature cache.
- **5 matching workers** —
  - `IdentifierWorker` (deterministic regex + content JSD)
  - `DistributionWorker` (first-letter + length-bucket JSD)
  - `TemporalWorker` (per-month JSD on dates)
  - `LateralWorker` (2-hop transitive — 0.2 will upgrade to a true graph
    pattern miner)
  - `StructuralWorker` (1 MB Bloom-filter set overlap, 7 hashes)
  - `EmbeddingWorker` (deterministic-hash fallback; BGE-M3 in 0.2)
- **Enterprise connectors** — Snowflake (key-pair auth), BigQuery
  (service-account JSON), Databricks (warehouse HTTP path + PAT).
  SQLAlchemy 2.0 covers Postgres / MySQL / MS SQL / Oracle.
- **FastAPI backend** — 15 endpoints, 4 roles (steward / reviewer /
  engineer / auditor), Bearer-token HMAC-SHA256 auth, stable
  `MESH_E0NN` error envelope, `ThreadPoolExecutor` job queue with
  `lock_project()` RWLock, ETag/If-None-Match on `/audit`.
- **Real artefacts** — `golden_records.csv`, `translation_tables/`,
  `validation_rules.yaml`, `fk_candidates.csv`, `temporal_windows.csv`,
  `executive_summary.html`, `compliance_readiness.html`.
- **Compliance generators** — RGPD Art. 35 DPIA, RGPD Art. 28 DPA, EU AI
  Act §1-8 Annex IV (markdown + JSON), ENS-media readiness — all derived
  from the in-memory evidence graph, no manual editing required.
- **Ed25519 audit log signer** — each entry is signed by a project key
  (generated on first run, persisted under `.mesh_silos_keys/`) and chained
  via SHA-256. `_iter_entries()` validates signature + chain on read.
- **GPG release signer** (`tools/sign_release.py`) — detached
  ASCII-armored signature over `release-<version>.SHA256SUMS`.
- **Production UI** — Next.js 16 + React 19 + TypeScript + Tailwind 4 +
  Shadcn/ui (new-york) + Cytoscape.js 3.34. 13 routes: Overview, Silos,
  Intake, Map, Results, Review, Artifacts, Compliance, Audit,
  Observability (+ 3 detail pages). Vendor-bundled Cytoscape for
  air-gap compatibility. Fallback fixture data so the UI renders even
  when the backend isn't running.
- **Docker + docker-compose** — multi-stage Dockerfile (builder runs the
  test suite, runtime image is `python:3.11-slim` with a non-root
  `mesh_silos` user), `frontend/Dockerfile` for the Next.js standalone
  build, full stack with Postgres 16.
- **CI** — matrix Python 3.11 / 3.12 / 3.13, coverage gate ≥ 85%,
  frontend-build job, release job gated on `verify` + `frontend-build`
  that runs `make sbom` + `softprops/action-gh-release`.
- **SBOM** — `tools/gen_sbom.sh` emits CycloneDX 1.5 JSON covering
  every direct + optional runtime dependency; resolves versions from
  the importable package, marks missing optional deps as
  `present: false`.

## Hard compliance guarantees (master prompt §2)

These are not aspirational — they are encoded in the test suite and
the air-gap guard.

| Requirement | How we guarantee it |
| ------------- | --------------------- |
| No outbound network | `socket.create_connection` is monkey-patched unless `MESH_ALLOW_NETWORK=1`; `mesh_silos check-air-gap` proves it. |
| No writes back to user data | Every connector inherits `ReadOnlyError`; `SiloAsset` is documented read-only. |
| Payroll refusal | `EXCLUDED_PATTERNS` in `core.py` lists `nomina`, `salario`, `payroll`, …; the orchestrator hard-excludes matches. |
| GDPR Art. 9 reduction | `SPECIAL_PATTERNS` (health, religion, …) reduces to `SPECIAL` instead of promoting. |
| EU AI Act Annex IV transparency | `write_eu_ai_act_annex_iv` writes §1-8 markdown + JSON. |
| Chain of custody | Ed25519 signatures over each audit-log entry + SHA-256 chain. |
| Open source licence | EUPL-1.2 throughout (`pyproject.toml`, `LICENSE`, headers). |
| Local-first | Zero required network deps; air-gap mode is the default. |

## Quick start

```bash
# Build the synthetic bank fixture + run end-to-end.
pip install -e ".[all]"
mesh_silos init my-bank
cd my-bank
mesh_silos silo add customers_es sqlite:./tests/fixtures/synthetic_bank/customers_es.sqlite
mesh_silos silo add accounts    parquet:./tests/fixtures/synthetic_bank/accounts.parquet
mesh_silos silo add kyc         json:./tests/fixtures/synthetic_bank/kyc_records.json
mesh_silos silo add crm         csv:./tests/fixtures/synthetic_bank/crm_export.csv
mesh_silos silo add branches    csv:./tests/fixtures/synthetic_bank/branches.csv
mesh_silos weave --out-dir out
mesh_silos verify --out-dir out
# → 29 MATCH pair(s), 4 artefact(s) + sha256 written.

# Or use the web UI:
cd frontend && npm install && npm run build && npm start
# → http://localhost:3000
```

`make verify` runs the canonical release check: fixtures → full test
suite (coverage-gated at 85%) → orchestrator end-to-end → air-gap probe.

## Verified state at tag time

```
164 tests in 11.2s — OK
Coverage: 89% (gate >= 85%)
mesh_silos verify --out-dir out
  promotion counts: {'MATCH': 29, 'CANDIDATE_LIKELY': 134, 'NO': 432}
  → 29 MATCH pair(s), 11 artefact(s) + sha256 written.
mesh_silos check-air-gap
  → [air-gap] OK — MESH_SILOS refused the network call.
```

## Known limitations (the AUDIT list)

We self-audit in `docs/AUDIT.md`. The big Sprint-3 targets:

- Real embedding model (BGE-M3) instead of the deterministic-hash
  fallback.
- 0.3 multi-tenant: ARQ + Redis instead of the in-process executor.
- Connector-specific profiling for parquet / JSON streaming.
- LLM-assisted lateral promotion (the `needs_lateral_upgrade` flag is
  already wired).

## Credits

Released under **EUPL-1.2**. See `LICENSE`, `docs/MASTER_PROMPT.md`,
`docs/USER_GUIDE.md` and `docs/AUDIT.md` for the full picture.
