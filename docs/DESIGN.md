# MESH_SILOS — Design (Sprint 1)

> **Historical stub.** This is the Sprint 1 design note, written when the
> project was four workers deep. It is kept for the reasoning, not as a
> description of the current tree — the tree is documented in
> [`ARCHITECTURE.md`](ARCHITECTURE.md). Read it as "this was the plan", never
> as "this is what ships". Concretely, the sprint map below is long since out
> out of date: `EmbeddingWorker` was suppressed in 0.8.36 as a sha256 fold
> duplicating `ValueOverlapWorker`, and v0.8.65 replaced its body with a seam
> that consumes vectors from a caller-installed backend — it is still not a
> default worker. Most of the "Sprint 3/4/5" items shipped under other
> names.

## Module layout

```
mesh_silos/
├── core.py                # CType, PII, Evidence, CandidatePair
├── cli.py                 # argparse-based CLI
├── connectors/            # SQLite, CSV, JSON, Parquet
├── profilers/             # schema (ctype), stats, pii
├── matching/              # orchestrator + workers + evidence graph
├── outputs/               # CSV / Parquet / JSON exporters
├── viz/                   # offline map.html
├── compliance/            # audit log (signed chain)
├── security/              # air-gap probe
├── slm/                   # (Sprint 3) embedded SLMs
├── embeddings/            # EmbeddingBackend protocol + set_backend()
├── extractors/            # (Sprint 2) PDF / DOCX / OCR
├── fabric/                # (Sprint 4) dbt / SQL / Cypher
├── translation/           # (Sprint 3) code tables
└── i18n/                  # en, es catalogues
```

## Promotion algorithm

See [`docs/CONVERSATION_LOG.md`](CONVERSATION_LOG.md) for the
rationale. The implementation is `CandidatePair.promotion()` in
`mesh_silos/core.py`:

1. Any `EXCLUSION` evidence ⇒ `EXCLUDED`.
2. Any `SPECIAL` evidence ⇒ `REDUCED`.
3. ≥1 strong evidence **and not vetoed** ⇒ `MATCH`. `VALUE_DISJOINT` is a
   veto: it blocks promotion to `MATCH` but never downgrades an existing
   strong-evidence match.
4. ≥2 medium evidence ⇒ `CANDIDATE_LIKELY`.
5. A high-confidence `SEMANTIC` verdict can nudge a pair across the
   threshold, but only with at least one non-`SEMANTIC` medium
   corroborating it — the model alone is not trusted.
6. Otherwise ⇒ `NO`.

Measured on the bundled synthetic bank: `{'NO': 335, 'MATCH': 23,
'CANDIDATE_LIKELY': 5}`.

## Threading model

The orchestrator profiles columns in parallel using
`ThreadPoolExecutor`. Connectors are required to be re-entrant: every
public method may be called from any thread. SQLite gets
`check_same_thread=False` and is opened with `mode=ro`; the
underlying file is only ever read.

Sprint 1 does not use `ProcessPoolExecutor` because the heavy
workloads (PDF extraction, embedding generation) ship in Sprint 2
and 3.

## Future work

* Sprint 2: `DistributionWorker`, `TemporalWorker`,
  `LateralWorker`, `StructuralWorker`, `EmbeddingWorker`.
  (All shipped. `EmbeddingWorker`'s sha256 fold was suppressed in 0.8.36 — it
  duplicated `ValueOverlapWorker`, slower — and v0.8.65 deleted it and left a
  real backend seam. It is still not in `DEFAULT_WORKERS`.)
* Sprint 3: `FrameworkWorker` (consumes the Knowledge Framework
  YAML), `slm_referee_worker.py` for ambiguous pairs.
  (`FrameworkWorker` shipped. `slm_referee_worker.py` does **not** exist
  on disk; arbitration is `SemanticWorker` plus `core.py`'s veto rules.)
* Sprint 5: bundled Cytoscape.js front-end.
