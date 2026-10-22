# MESH_SILOS 0.2.0 — security, UX, multi-vertical fixture, European LLM

Released: 2026-09-16 · EUPL-1.2 · <https://github.com/PABLO-BOLADO/MESH_SILOS>

> **EUPL-1.2** · `pip install silos` · zero outbound network calls
> · 213 tests · 89% coverage · all sprints 0.1.x shipped.

Sprint 0.2 takes MESH_SILOS from "0.1.0 works" to "0.2.0 is ready for a
real evaluation on three verticals". Five sprints of work, no
shortcuts, all four hard-compliance guarantees from the master
prompt §2 preserved.

## What's in 0.2.0

### Security (Sprint 0.1.1)

- **Real auth** — `/auth/token` requires username + password.
  Argon2id-hashed multi-user store (SQLite at `$MESH_AUTH_DB`),
  HMAC-SHA256 JWT-shaped tokens with `iat`/`nbf`/`exp`/`aud`/`iss`
  /`jti`, bootstrap admin from env vars.
- **Security headers** middleware — CSP, HSTS, `X-Content-Type-
  Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy:
  no-referrer`, `Permissions-Policy`, COOP, CORP.
- **Rate limiting** on `/auth/token` (5 / minute / IP, configurable
  via env, disabled in tests).
- **URI validator** with scheme allowlist + path-traversal block.
  `$MESH_DATA_ROOT` is the boundary; paths that escape it return
  `MESH_E001`.
- **CORS hardening** — refuses the credentials + wildcard
  combination that bites most prod deployments.
- **Realistic compliance scores** — `_compliance_payload` derives
  numbers from on-disk artefacts + signed audit log; no more
  hard-coded 0.92 / 0.88 / 0.81 / 0.74.

### UI / UX (Sprint 0.1.2) — Framer Motion

- `framer-motion@11` installed. `<MotionConfig reducedMotion="user">`
  at the layout root so every animation respects the OS-level
  preference.
- **Sidebar** — brand mark micro-interaction, staggered group
  entrance, `layoutId` pill that springs between sections on
  route change.
- **Page transitions** — fade-in + 8 px slide on every route, keyed
  on `pathname`.
- **Skeleton primitives** — shimmer bar with sweeping gradient;
  `KpiSkeletonStrip` / `CardSkeleton` / `TableSkeleton` for the
  common layouts.
- **KPI cards** — hover lifts, tap squashes, icon springs in, value
  uses a smooth `CountUp` (0 → value over 0.9 s, ease-out-quint).
- **Overview page** — staggered KPI strip entrance, per-bucket
  Promotion breakdown animates in left-to-right, recent-runs table
  rows cascade in, compliance check-pills spring in.
- **Dark mode** transitions restored — removed
  `disableTransitionOnChange`.

### Multi-vertical fixture (Sprint 0.2)

- **6 silos across banca / seguros / salud**: ES bank (SQLite),
  PT bank (SQLite), insurance policies (CSV), insured persons
  (JSON), public-health (SQLite), hospital episodes (Parquet).
- **Hard crosswalk** — no shared key column. The same 60 people
  appear under different ID formats:
  - DNI ES `"12345678A"` (Real Decreto 557/2011 checksum)
  - NIF PT `"123456789"` (Decreto-Lei 14/2013 mod-11 checksum)
  - `"12.345.678-A"` in polizas
  - raw DNI in asegurados JSON
  - DNI + SIP in salud_publica
  - SIP in hospital episodios (Parquet)
- Spanish IBAN with real check digits (ISO 13616 + ECBS TR201).
- 100 ICD-10-CM codes sampled from the WHO list.
- SIP format with checksum letter.
- Real Spanish postal-code prefixes (01-52).
- Three date formats: ISO-8601 / DD/MM/YYYY / "15 ene 2024".
- Spanish phone (+34 6XX XX XX XX) and Portuguese (+351 9X XXX XXXX).
- 220 hospital episodes with diagnosticos + procedimientos + coste.
- 90 polizas with ramo / prima / agente / estado.
- Manifest in `fixture.json` with sha256 of every artefact;
  fixture is deterministic across runs.

### Semantic reasoner layer (Sprint 0.3) — European LLM

- **`mesh_silos/slm/reasoner.py`** — HTTP client to a local llama.cpp
  server (`/v1/chat/completions`). Strict, deterministic output
  parser for `VERDICT` / `CONFIDENCE` / `RATIONALE` in Spanish.
- **`SemanticWorker`** — orchestrates the reasoner for
  `CANDIDATE_LIKELY` pairs; emits `SEMANTIC` evidence records with
  the model's confidence as the score.
- **`DisabledReasoner`** — no-op fallback when
  `MESH_LLM_DISABLED=1` (default during tests).
- **Graceful degradation** — never blocks the pipeline on LLM
  availability; logs once on first unavailability, then falls back
  to algorithmic promotion.
- **Air-gap safe** — uses `urllib` (inherits the
  `socket.create_connection` guard), only talks to `127.0.0.1`.
- **No DeepSeek, no Qwen** — base is `OpenEuroLLM-1B-Instruct`
  (EuroHPC, Apache-2.0).

### QLoRA training pipeline (Sprint 0.4) — slim European LLM

- **`mesh_silos train dataset`** — turn a weave.json into a balanced
  SFT dataset (chat-format examples, round-robin oversampling).
- **`mesh_silos train qlora`** — QLoRA fine-tune loop with lazy
  imports of torch/transformers/peft/bitsandbytes/trl. r=64,
  alpha=128, 4-bit NF4 with double quant + bf16 compute.
- **`mesh_silos train merge`** — fold the LoRA adapter into the base,
  then quantise to GGUF Q4_K_M via llama.cpp. Auto-detects
  llama.cpp in common locations; falls back gracefully when
  the binaries aren't on PATH.
- **`docs/FINE_TUNE.md`** — operational guide covering
  prerequisites, the 5-step workflow, hyperparameter table,
  slimming options, wire-up, guarantees.

### Bench + integration (Sprint 0.5)

- **`tools/bench_slm.py`** — measure promotion accuracy on the
  multi-vertical fixture with and without the reasoner. Reports
  precision / recall / F1 on MATCH, plus a per-class confusion
  matrix and elapsed seconds.
- **End-to-end test** (`test_e2e_release.py`) — verifies the
  full release flow: `mesh_silos train dataset --help` works, the
  fixture → verify → SFT dataset pipeline produces all three
  verdict classes, the compliance bundle is complete,
  `tools/bench_slm.py` runs end-to-end.

## Hard compliance guarantees (master prompt §2)

| Requirement | How we guarantee it |
| ------------- | --------------------- |
| No outbound network | `socket.create_connection` patched by default; `mesh_silos check-air-gap` proves it; llama.cpp only listens on 127.0.0.1. |
| No writes back to user data | Every connector inherits `ReadOnlyError`; URI validator blocks traversal outside `$MESH_DATA_ROOT`. |
| Payroll refusal | `EXCLUDED_PATTERNS` hard-excludes matches; orchestrator's promotion rule gives `EXCLUSION` the highest precedence. |
| GDPR Art. 9 reduction | `SPECIAL_PATTERNS` reduces to `REDUCED`, never promotes to `MATCH`. |
| EU AI Act Annex IV transparency | `write_eu_ai_act_annex_iv` writes §1-8 markdown + JSON. |
| Chain of custody | Ed25519 signatures over each audit-log entry + SHA-256 chain. |
| Open source licence | EUPL-1.2 throughout. |
| Local-first | Air-gap mode is the default; no telemetry. |
| European AI | No DeepSeek / Qwen / US closed-source; OpenEuroLLM-1B-Instruct (EuroHPC). |

## Verified state at tag time

```
213 tests in 30.1 s — OK
Coverage: 89% (gate >= 85%)
mesh_silos verify (multi-vertical fixture)
  promotion counts: {'MATCH': 21, 'CANDIDATE_LIKELY': 1158, 'NO': 1306, 'REDUCED': 2}
  → 11 artefacts + sha256 + compliance bundle
mesh_silos check-air-gap
  → [air-gap] OK — MESH_SILOS refused the network call.
tools/bench_slm.py --fixture out/fixtures_mv
  algorithmic baseline: P=0.714 R=0.405 F1=0.517 (4.4 s)
```

## Migration from 0.1.x

0.2.0 keeps the 0.1.0 artefact format (`weave.json`,
`id_crosswalk.{csv,parquet}`, etc.) and the 0.1.0 CLI surface
(`init`, `silo`, `weave`, `verify`, …). New in 0.2.0:

- `mesh_silos train dataset|qlora|merge` — new top-level subcommand.
- `POST /auth/token` now requires username + password; the old
  `{"sub": "x", "role": "steward"}` body is gone. Operators must
  seed a bootstrap user via `MESH_BOOTSTRAP_USER` /
  `MESH_BOOTSTRAP_PASSWORD`.
- New env vars: `MESH_AUTH_DB`, `MESH_DATA_ROOT`,
  `MESH_LLM_URL`, `MESH_LLM_MODEL`, `MESH_LLM_DISABLED`,
  `MESH_AUTH_RATELIMIT_DISABLE`.
- Compliance numbers are derived from real artefacts; if you
  were hard-coding them in dashboards, remove those overrides.

## Known limitations / Sprint 0.3 targets

- **Real LoRA adapter** for `silos-slm` — the QLoRA pipeline runs
  on a GPU host; the smoke test on this machine only covers the
  dataset builder (the GPU stack isn't installed). When the
  adapter is trained, the orchestrator's `SemanticWorker` will
  consume it via `MESH_LLM_URL`.
- **Lateral worker** is still a stub — `needs_lateral_upgrade`
  flag is wired but the actual pattern-miner is Sprint 0.3 work.
- **Knowledge distillation** of the 7B teacher into the 1B
  student — listed in `docs/FINE_TUNE.md` §6 as a Sprint 0.3
  alternative.
- **Multi-tenant backend** — the in-process FastAPI state is fine
  for single-user / single-tenant (the master-prompt §10
  deployment shape). Multi-tenant moves to ARQ + Redis in 0.3.

## Credits

Released under **EUPL-1.2**. See `LICENSE`, `docs/MASTER_PROMPT.md`,
`docs/USER_GUIDE.md`, `docs/AUDIT.md`, `docs/FINE_TUNE.md`.
