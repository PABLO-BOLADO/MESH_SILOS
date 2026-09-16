# silomap — Design (Sprint 1)

> Stub. Full design notes ship with Sprint 2.

## Module layout

```
silomap/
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
├── embeddings/            # (Sprint 2) BGE-M3
├── extractors/            # (Sprint 2) PDF / DOCX / OCR
├── fabric/                # (Sprint 4) dbt / SQL / Cypher
├── translation/           # (Sprint 3) code tables
└── i18n/                  # en, es catalogues
```

## Promotion algorithm

See [`docs/CONVERSATION_LOG.md`](CONVERSATION_LOG.md) for the
rationale. The implementation is `CandidatePair.promotion()` in
`silomap/core.py`:

1. Any `EXCLUSION` evidence ⇒ `EXCLUDED`.
2. Any `SPECIAL` evidence ⇒ `REDUCED`.
3. ≥1 strong evidence ⇒ `MATCH`.
4. ≥2 medium evidence ⇒ `CANDIDATE_LIKELY`.
5. Otherwise ⇒ `NO`.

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
* Sprint 3: `FrameworkWorker` (consumes the Knowledge Framework
  YAML), `slm_referee_worker.py` for ambiguous pairs.
* Sprint 5: bundled Cytoscape.js front-end.