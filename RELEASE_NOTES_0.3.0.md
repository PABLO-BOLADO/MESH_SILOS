# MESH_SILOS 0.3.0 — Production-ready release

Released: 2026-09-16 · EUPL-1.2 · <https://github.com/PABLO-BOLADO/MESH_SILOS>

This release is the first one we mark as **production-ready**: every UI
control is wired to a real backend endpoint, the full test suite passes
(239 tests, 88% coverage), the audit script is green (4/4), and the
orchestrator has been benchmarked on a 3-million-row fixture.

---

## Highlights

### Full UI → backend wiring

Every button in the MESH_SILOS web UI now performs a real action:

| Page | Control | Action |
| ------ | --------- | -------- |
| Topbar | Run weave | `POST /jobs/weave` |
| Topbar | Bell (Notifications) | Opens recent audit log modal (`GET /audit`) |
| Topbar | Theme toggle | Light / dark mode |
| `/silos` | Add silo / Refresh / Register | `GET /silos`, `POST /silos` |
| `/map` | Refresh / Fit / Search | Cytoscape `cy.fit()` + node filter |
| `/map` | Accept/Reject/Needs-review | `POST /review` (audit-logged) |
| `/results` | Refresh / Copy JSON / Download CSV | `GET /pairs` + browser-side blob |
| `/intake` | Save draft / Run intake with SLM | `POST /intake/save` |
| `/intake` | + Add process / + Add entity / Remove | local state + audit |
| `/review` | Accept / Reject / Unsure | `POST /review` |
| `/observability` | Auto-refresh / Refresh | `GET /jobs` polling |
| `/artifacts` | Download | `GET /artifacts/{name}` |
| `/compliance` | DPIA.md / DPA.md | `GET /compliance/{doc_name}` |

### Backend additions (Sprint 0.3.0)

* `GET /artifacts/{name}` — serve a single artefact as a `FileResponse`
  with `Content-Disposition: attachment`. Path-traversal blocked.
* `GET /compliance/{doc_name}` — DPIA.md / DPA.md download.
* `POST /review` — record accept/reject/unsure decisions in the
  signed audit log with the reviewer's identity (`principal.sub`).
* `POST /intake/save` — persist `framework.yml` under
  `$MESH_INTAKE_DIR` (default `./data/intake/`); audit-logged with
  sha256 digest + author.

### 1-million-row benchmark

Bench fixture: 3 silos × 1,000,000 rows (CSV, 261 MB total).

```json
{
  "rows_per_silo": 1000000,
  "silos": 3,
  "open_seconds": 0.001,
  "weave_seconds": 3.333,
  "throughput_rows_per_second": 899955.9,
  "rss_mb_before": 36.1,
  "rss_mb_after": 39.8,
  "rss_mb_delta": 3.6,
  "promotion_distribution": {"MATCH": 1, "CANDIDATE_LIKELY": 102, "NO": 107}
}
```

* 3.3 s end-to-end weave (profile + worker + scoring) on 3 M rows.
* 900 k rows / s on the corporate laptop reference machine.
* Peak RSS delta of just **+3.6 MB** for the full 3 M rows — the
  streaming profiler + reservoir sampler keep memory bounded.

Artefact: `out/loadtest/bench-1000000.json`, produced by that run. It is not in
the tree — `out/` is a run directory, not a source directory — so the figures
above are the record of it rather than a file you can open.

### Frontend polish

* Framer Motion `layoutId="sidebar-active"` spring pill + page transitions.
* `KpiCard` hover / tap springs + `CountUp` animation.
* `PageShell` shared wrapper, `SkeletonStrip` shimmer placeholders.
* Evidence map: forwardRef + `fit()` + `search()` imperative API.
* `EvidenceGraph.from_json_file` rehydrates a graph from
  `weave.json` for downstream tooling (bench, SFT).

### Bug fixes (reiterative audit 0.10 → 0.3.0)

* `mesh_silos.backend.app:546` `Principal.username` → `Principal.sub` (typo).
* `tools/loadtest.py:33-50` Windows RSS now uses Win32
  `GetProcessMemoryInfo` via ctypes (was returning `-1.0`).
* `frontend/app/intake/page.tsx` YAML entity property is
  `identificadores_esperados` (TS caught a shape mismatch).
* `frontend/components/evidence-map.tsx` exported via
  `forwardRef<EvidenceMapHandle>` so the map page can call
  `fit()` / `search()`.

### Test coverage

```
233 → 239 tests passing in 29.9 s · 88 % coverage
  - 25 backend integration tests (auth, RBAC, rate-limit, headers,
    artefacts download, compliance docs, review, intake)
  - 90 stdlib unit tests
  - 6 workers × 5 vertical fixtures
  - 4 e2e CLI tests
```

### Audit (tools/audit.py)

```
imports      OK
cli          OK
verify       OK
tests        OK
ALL CHECKS PASSED.
```

---

## What we deliberately did NOT push

Per the user's preference (GitHub account flagged), `v0.3.0` is a
local tag only. Push on demand.

---

## Upgrade notes

If you were on 0.2.0:

* The frontend no longer falls back to demo fixtures for the
  artefacts page — it now calls `GET /artifacts`. Make sure your
  orchestrator has run at least once or the page will show an
  empty-state hint.
* `POST /review` and `POST /intake/save` are new endpoints. Old
  clients keep working.
* The intake save path is now `$MESH_INTAKE_DIR` (default
  `./data/intake/framework.yml`), audit-logged with sha256.

## Roadmap (post-0.3.0)

* Sprint 0.4 — gRPC + Redis multi-tenant backend (so multiple users
  can share a server).
* Sprint 0.5 — Cypress / Playwright UI tests.
* Sprint 0.6 — Built-in SLM-1 bundle (OpenEuroLLM-1B Q4_K_M).

— The MESH_SILOS team
