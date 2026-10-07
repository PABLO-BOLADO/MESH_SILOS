# Changelog

All notable changes to SILOS are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/) and the project adheres to
[Semantic Versioning](https://semver.org/).

**Provenance.** Entries for 0.2.0–0.5.0 are derived from the corresponding
`RELEASE_NOTES_*.md` files. 0.6.x and 0.7.x were cut under time pressure: 0.6.1
through 0.6.5 and 0.7.1 shipped **without tags and without release notes**, so
those entries are reconstructed from their commit subjects, which are the only
surviving record of what changed. Where a patch had no release note, its entry
is as short as the evidence allows — it is not padded.

**Link note.** 0.6.1–0.6.5 and 0.7.1 are listed below but have no corresponding
`v0.x.y` tag. Those patches were cut under time pressure and the tag was
skipped; the release notes were skipped with it. It means the git history, not
this file, is the only record of what those five patches did.

---

## [Unreleased]

### Fixed

* `cmd_init` still overwrites an existing `README.md` — the bug that keeps
  eating the repository README on every full test run
  (`silos/cli.py:141-149`, `tests/integration/test_cli.py:51-54`).

### Documentation

* Added `CONTRIBUTING.md` and `docs/ARCHITECTURE.md`, the latter including a
  verified list of outstanding technical debt.
* Rewrote the README to describe what the tool actually does, with measured
  numbers instead of aspirations.

---

## [0.7.2] — 2026-10-07

### Fixed

* **The installed package works, which the checkout never proved.**
  `tools/_verify_wheel_install.py` was added as a release gate: it builds the
  wheel, installs it into an isolated environment *outside* the repository, and
  asserts the console script actually runs. The source tree had been passing
  while the shipped artefact was not trustworthy.
* Computed compliance readiness — the hardcoded self-awarded score is gone, and
  every control is derived from evidence in the artefacts
  (`silos/compliance/readiness.py`).
* Audit chain integrity is now verifiable (`tools/_verify_audit_chain.py`).
* SQL connector: untrusted identifiers are validated rather than interpolated.

### Added

* The release verifiers were promoted from ad-hoc scripts into `tools/` and made
  robust enough to run in CI order (`tools/ci.py`).

---

## [0.7.1] — 2026-10-07

*No tag. Reconstructed from commit subject: "computed compliance, intact audit
chain, working SQL connector". Superseded by 0.7.2, which hardened all three.*

---

## [0.7.0] — 2026-10-07

### Added

* **The UI can finally show real data.** The frontend was built and wired to the
  backend; see 0.6.3 for why this was still broken three releases earlier.
* Findings F3 and F7 closed: the air-gap was properly closed and the evidence
  records were made honest about what they do and do not prove.
* CSP allow-list regenerated for the 0.7.0 build (`csp_hashes.json`).

---

## [0.6.5] — 2026-10-07

### Fixed

* **The shipped UI was a blank page; four product pages did not exist.**
  Found after 0.6.0 shipped a UI that passed every test — the tests covered the
  API and nothing covered "does the built page load data".

*No tag.*

---

## [0.6.4] — 2026-10-07

### Added

* Rate limiting and token revocation, **verified by mutation**: the middleware
  is written so that removing it turns a specific test red.

*No tag.*

---

## [0.6.3] — 2026-10-07

### Fixed

* **The UI was never talking to the backend.**
* F7: `/version` no longer publishes the exact Python patch version or
  `platform` on a deliberately-public route (`backend/app.py:1124-1143`).
* `test_version_matches_cli_output` asserted a hardcoded `"0.1"` and therefore
  failed on every release from 0.1.1 onward — the team had learned to ignore a
  red test. It now asserts the version the package actually reports
  (`tests/integration/test_cli.py:39-44`).

*No tag.*

---

## [0.6.2] — 2026-10-07

### Security

* **SQL injection via untrusted table names**, which produced MATCH-level false
  positives. Identifiers are now validated against a strict pattern before use.

*No tag.*

---

## [0.6.1] — 2026-10-07

### Fixed

* **The backend was unusable; six production bugs fixed.**

*No tag.*

---

## [0.6.0] — 2026-10-07

### Added

* **Accuracy over counts: `ValueOverlapWorker` + golden scoring.** The first
  version that looks at actual values rather than column shape, and the reason
  the promotion ladder has a veto (`silos/core.py:301-311`): two categorical
  columns can share a shape and no values, and shape alone must not promote them.
* Two-layer UI, honest data provenance in the UI, mobile navigation.

### Changed

* **This is the release that made earlier accuracy numbers invalid.** More
  promoted pairs is not the goal; a promoted pair that is wrong is worse than a
  missing one.

---

## [0.5.3] — 2026-09-17

* CSV connector auto-sniffing, plus a 1M-row benchmark.

## [0.5.2] — 2026-09-16

* Public-data fixture and a connector smoke test.

## [0.5.1] — 2026-09-16

* Fixed the LLM tie-breaker; added bench diagnostics.

---

## [0.5.0] — 2026-09-16

### Added

* **Hardening (Mejora 1):** CSRF double-submit token on every state-changing
  endpoint; `RequestSizeLimitMiddleware`; YAML intake schema validation; tighter
  `pair_key` and silo URI validation on `ReviewRequest`.
* **Connector resilience (Mejora 2):** hostile tables are skipped and logged
  rather than aborting the whole profile.
* **Semantic reasoner (Mejora 3):** LRU cache on repeated pair calls; an i18n
  parser accepting Spanish, English and Portuguese; llama.cpp calls serialised
  for thread safety; fixed `SemanticWorker.candidates()` returning the wrong
  thing; `UNCERTAIN` verdicts dropped rather than promoted.
* **Bench harness (Mejora 4), UX (Mejora 5), observability (Mejora 6),** OpenAPI
  tagging (Mejora 7), code-quality pass (Mejora 8).

---

## [0.4.0] — 2026-09-16

### Changed

* **Fully self-contained; no external model server.** Inference moved in-process
  via `llama-cpp-python`, the European GGUF model is downloaded with the
  install, and HF→GGUF conversion plus re-quantisation is implemented in pure
  Python. `RELEASE_NOTES_0.3.0.md` shipped a reasoner that required a separate
  llama.cpp server the operator had to run by hand.

---

## [0.3.0] — 2026-09-16

### Added

* Full UI↔backend wiring.
* 1-million-row benchmark.
* `tools/audit.py`, and a set of bug fixes from a reiterative audit
  (Sprint 0.10 → 0.3.0).
* `EvidenceGraph.from_json_file` for rehydrating a saved graph.

### Removed

* Whatever 0.3.0 deliberately declined to push — see the "What we deliberately
  did NOT push" section of `RELEASE_NOTES_0.3.0.md`.

---

## [0.2.0] — 2026-09-16

### Added

* **Security (Sprint 0.1.1):** real `/auth/token` auth; security-headers
  middleware (CSP, HSTS, `X-Content-Type-Options`); rate limiting on the token
  endpoint; a URI validator with a scheme allowlist and path-traversal block;
  CORS hardening; realistic (derived, not invented) compliance scores.
* **UI/UX (Sprint 0.1.2):** Framer Motion sidebar, page transitions, skeleton
  primitives, KPI cards, staggered overview entrance, dark-mode transitions.
* **Multi-vertical fixture (Sprint 0.2):** 6 silos across banking / insurance /
  health. Deliberately a *hard* crosswalk — no shared key column.
* **Semantic reasoner (Sprint 0.3):** `silos/slm/reasoner.py` as a local HTTP
  client to llama.cpp; `SemanticWorker`; `DisabledReasoner` fallback; graceful
  degradation; air-gap safe via `urllib`. European base model
  (`OpenEuroLLM-1B-Instruct`) — no DeepSeek, no Qwen.
* **QLoRA training pipeline (Sprint 0.4):** `silos train dataset|qlora|merge`,
  plus `docs/FINE_TUNE.md`.

---

## [0.1.0] — 2026-09-16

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
* **Outputs**: `silos.outputs.csv_export`, `parquet_export`, `json_export`.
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
  sockets outside the interpreter are not blocked. **Still true today** —
  see `docs/ARCHITECTURE.md` §7.

---

[Unreleased]: https://github.com/PABLO-BOLADO/SILOS/compare/v0.7.2...HEAD
[0.7.2]: https://github.com/PABLO-BOLADO/SILOS/compare/v0.7.0...v0.7.2
[0.7.0]: https://github.com/PABLO-BOLADO/SILOS/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/PABLO-BOLADO/SILOS/compare/v0.5.3...v0.6.0
[0.5.3]: https://github.com/PABLO-BOLADO/SILOS/compare/v0.5.2...v0.5.3
[0.5.2]: https://github.com/PABLO-BOLADO/SILOS/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/PABLO-BOLADO/SILOS/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/PABLO-BOLADO/SILOS/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/PABLO-BOLADO/SILOS/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/PABLO-BOLADO/SILOS/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/PABLO-BOLADO/SILOS/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/PABLO-BOLADO/SILOS/releases/tag/v0.1.0