# Master prompt — bootstrapping [nombre-tbd]

> This is a *self-contained* brief. Paste it into a fresh AI-coder session
> (Cursor, Continue.dev, Windsurf, MiniMax Code, Claude Code, etc.) to
> start the project from zero. The session is the source of truth from
> this point on. Nothing outside this brief is required.

> **Read this first if you are auditing rather than bootstrapping.** This
> brief is the *original greenfield spec*, written before any code existed.
> Its file tree and its model choices are a **plan**, not a report of the
> tree: several entries never got built and a few contradict the shipped
> product (the spec names DeepSeek; the product is EU-first on
> `OpenEuroLLM`). Where the two disagree, the tree and
> [`ARCHITECTURE.md`](ARCHITECTURE.md) are right and this document is
> history. What is still binding is the non-negotiable principles table and
> the anti-slop rules.
>
> **On the name, since this brief is full of `silomap`.** That was a
> placeholder the brief itself says to keep "until the user renames it"
> (section 14), and the name has since been settled: the distribution is
> **`mesh-silos`** -- `mesh_silos` is taken on PyPI by an unrelated Selenium
> wrapper -- while the import name and the console script are **`mesh_silos`**.
> So `python -m silomap` below is not a command that works; `python -m
> silos` is, and every `silomap/` in the file tree below stands for
> `mesh_silos/`.

---

## 1. The project in one paragraph

A 100 % local, 100 % offline, open-source CLI + thin web UI for
multinational midsize companies (commercial banks, insurers, retailers,
industrial groups) that need to consolidate reporting across dozens of
internal silos — without buying a datalake, running a multi-year MDM
project, or moving any data.

The tool reads each silo (databases, Excel, CSV, JSON, Parquet, PDFs,
Word docs, datalakes via federation). It produces a *virtual* mapping:
joins, hierarchies, translation tables, validation rules, golden
records — exported as CSV / Parquet / SQL / dbt / Neo4j / Power BI /
Tableau / Looker artefacts. Never materialises data, never executes
anything in the user's infrastructure, never phones home.

EU-first compliance posture: RGPD + LOPDGDD + EU AI Act + ENS-media,
payroll hard-excluded, air-gap-capable, EUPL 1.2 licence.

---

## 2. Non-negotiable principles

These are constraints, not aspirations. Reject any feature that
violates one of them.

| # | Principle |
| --- | --- |
| 1 | **Local-first.** All execution on the user's machine or on-prem. No outbound network calls after install. |
| 2 | **Read-only on user data.** The tool never writes to user silos. Outputs are *artefacts* the user chooses to deploy. |
| 3 | **No migration by default.** Logical mappings only. Materialisation is opt-in, per-output. |
| 4 | **Match by content, not by column name.** Headers are at most a weak signal. Primary evidence is the *content* of values (distribution, format, semantic embedding, statistical profile). Two columns with the same name are not promoted. |
| 5 | **Deterministic orchestrator, SLM as arbiter.** The matching engine is rule-based and parallel. SLMs are only used to adjudicate ambiguous pairs the rules cannot decide. |
| 6 | **Never payroll.** Nóminas, salario, IRPF, mutua, finiquito, cotización, afiliación sindical, salud laboral, sanciones disciplinarias — hard-excluded. Detected and refused. |
| 7 | **GDPR special categories explicit.** Health, ideology, sexual orientation, biometric, criminal records, racial/ethnic origin — detected by column-name + content and refused or reduced to pseudonymised statistics. |
| 8 | **EU AI Act transparency.** Every SLM inference is logged: input hash, prompt, output, model version, decision impact. |
| 9 | **No telemetry.** No analytics, no crash reports, no usage metrics, no auto-update. |
| 10 | **Verifiable chain of custody.** Every artefact has a SHA-256 of its inputs and outputs. Releases are GPG-signable (`tools/sign_release.py`). Dependencies have a declared **floor** (`>=`, each pinned to the oldest version the repo actually exercises) and the SBOM is regenerable via `tools/gen_sbom.py`. Note what this is *not*: dependencies are **not** pinned to exact versions, and a custody claim needs an external trust anchor (MESH_AUDIT_PUBLIC_KEY_HEX); without it the audit log is only internally consistent. |
| 11 | **Auditor-first.** Every match decision has an explanation a non-technical compliance officer can read. |
| 12 | **The user owns everything.** Documents uploaded for the SLM-2 intake, the resulting Knowledge Framework, the audit log, the embeddings cache, and the user-trained model are encrypted at rest on the user's machine and can be wiped with one command. |

---

## 3. Target user

**Primary.** Data Architects, Heads of Data, BI Leads, Risk Officers,
Compliance Officers, CFO/CDO offices of:

- Commercial banks (multi-country EU + Latam).
- General and health insurers.
- Multinational retailers with fragmented POS / e-commerce / supply chain.
- Industrial multinationals with fragmented ERP instances.

**Out of scope.** Pure SMBs, public-sector entities (require ENS-alto,
future work), real-time streaming use-cases (batch only).

---

## 4. Architecture overview

```
┌──────────────────────────────────────────────────────────────────────────┐
│  USER (Steward / Analyst / Engineer)                                     │
│  Web UI (Simple / Advanced)  ·  CLI  ·  REST  ·  TUI                     │
└────────────────────────────────────┬─────────────────────────────────────┘
                                     │
        ┌────────────────────────────┼───────────────────────────────────┐
        │                            │                                   │
        ▼                            ▼                                   ▼
┌───────────────────┐         ┌──────────────────┐           ┌────────────────────────┐
│ INTAKE            │         │ SILO ENGINEERING │           │ GOVERNANCE             │
│ SLM-2 (Reasoner)  │         │ Connectors       │           │ RBAC + Keycloak        │
│ Document loader   │         │ Extractors       │           │ Audit log (signed)     │
│ Knowledge Fwk YML │         │ Profilers        │           │ DPIA / DPA generators  │
│ Wizard            │         │ PII detection    │           │ EU AI Act logging      │
└─────────┬─────────┘         └─────────┬────────┘           └────────────┬───────────┘
          │                            │                              │
          └────────────┬───────────────┘                              │
                       ▼                                              │
              ┌─────────────────────┐                                 │
              │ ORCHESTRATOR        │                                │
              │ Rule-based, parallel │                                │
              │ 8-10 workers         │                                │
              │ Evidence graph       │                                │
              │ Consolidation        │                                │
              └─────────┬───────────┘                                │
                        │                                            │
                        ▼                                            │
            ┌────────────────────────────┐                           │
            │ FABRIC GENERATOR           │                           │
            │ dbt project · SQL views    │                           │
            │ Cypher · crosswalks       │                           │
            └─────────┬──────────────────┘                           │
                      │                                              │
                      ▼                                              │
            ┌────────────────────────────┐                           │
            │ EXPORTERS                  │◄──────────────────────────┘
            │ CSV · Parquet · JSON · SQL │
            │ dbt · Neo4j · Power BI    │
            │ Tableau · Looker          │
            │ Great Expectations · Soda │
            └────────────────────────────┘
                      │
                      ▼
            ┌────────────────────────────┐
            │ MAP VIEW (interactive HTML)│
            │ Cytoscape.js / offline SVG │
            └────────────────────────────┘
```

Both SLMs are embedded in-process via `llama-cpp-python`. No cloud API,
no daemon of its own.

---

## 5. Repo layout (target for 0.1)

```
silomap/
├── docs/
│   ├── DESIGN.md
│   ├── ITINERARY.md
│   ├── LOOSE_ENDS.md
│   ├── ANTI_SLOP.md
│   ├── USER_GUIDE.md
│   └── CONVERSATION_LOG.md            # not transcribed from a chat;
│                                       #  captures the project's DNA
├── pyproject.toml
├── uv.lock                            # if using uv
├── README.md
├── LICENSE                            # EUPL 1.2
├── CHANGELOG.md
├── SECURITY.md
├── CONTRIBUTING.md
├── CITATION.cff
├── Makefile                           # verify, test, demo, fixtures, clean
├── silomap/                           # import name; rename after naming
│   ├── __init__.py                    # __version__, __licence__
│   ├── __main__.py                    # `python -m silomap <cmd>`
│   ├── cli.py
│   ├── core.py                        # CType, PII, Evidence, CandidatePair,
│   │                                  # EXCLUDED_PATTERNS
│   ├── connectors/
│   │   ├── base.py
│   │   ├── sqlite_connector.py
│   │   ├── csv_connector.py
│   │   ├── json_connector.py
│   │   ├── parquet_connector.py
│   │   ├── excel_reader.py            # 0.2, uses openpyxl
│   │   ├── excel_writer.py            # stdlib Open XML
│   │   ├── postgres_connector.py
│   │   ├── bigquery_connector.py
│   │   ├── snowflake_connector.py
│   │   └── ...                         # stub the rest, fill in over time
│   ├── profilers/
│   │   ├── schema.py                  # ctype detection
│   │   ├── stats.py                   # histogram, HLL, JSD
│   │   └── pii.py                     # header + ctype → PII level
│   ├── extractors/
│   │   ├── pdf.py
│   │   ├── docx.py
│   │   └── ocr.py
│   ├── matching/
│   │   ├── orchestrator.py
│   │   ├── workers/
│   │   │   ├── identifier_worker.py
│   │   │   ├── distribution_worker.py
│   │   │   ├── embedding_worker.py    # 0.2 — SUPPRESSED 0.8.36, inert, not a default worker
│   │   │   ├── temporal_worker.py     # 0.2
│   │   │   ├── structural_worker.py   # 0.2
│   │   │   ├── lateral_worker.py      # 0.2
│   │   │   ├── framework_worker.py    # 0.3
│   │   │   └── slm_referee_worker.py  # NEVER BUILT - not on disk; SemanticWorker does this role
│   │   └── evidence_graph.py
│   ├── translation/               # code_tables.py planned; shipped as mesh_silos/i18n + mesh_silos/translation/
│   │   └── code_tables.py             # enum/enum crosswalk generator
│   ├── fabric/
│   │   ├── route_builder.py
│   │   ├── routes_to_dbt.py
│   │   ├── routes_to_sql.py
│   │   ├── routes_to_cypher.py
│   │   ├── routes_to_powerbi.py       # 0.3+
│   │   ├── routes_to_tableau.py       # 0.4+
│   │   └── routes_to_looker.py        # 0.4+
│   ├── outputs/
│   │   ├── csv_export.py
│   │   ├── parquet_export.py
│   │   ├── json_export.py
│   │   └── sql_export.py              # multi-dialect
│   ├── compliance/
│   │   ├── audit_log.py               # signed Ed25519
│   │   ├── rgpd.py
│   │   ├── dpia.py
│   │   ├── dpa.py
│   │   └── ai_act.py
│   ├── security/
│   │   ├── crypto.py                  # AES-256-GCM, Argon2id
│   │   ├── secrets.py
│   │   ├── air_gap.py
│   │   └── sbom.py
│   ├── slm/
│   │   ├── embedded.py                # NEVER BUILT — the wrapper is mesh_silos/slm/reasoner.py
│   │   ├── interpreter.py             # NEVER BUILT — not on disk
│   │   ├── reasoner.py                # SLM-2 — shipped as OpenEuroLLM-1B-Instruct, NOT DeepSeek (see §5)
│   │   ├── chat.py                    # NEVER BUILT - not on disk
│   │   └── fine_tuner.py              # NEVER BUILT — not on disk; see mesh_silos/slm/train/qlora.py
│   ├── embeddings/
│   │   └── content_embedder.py        # NEVER BUILT — not on disk; no embedding model ships with MESH_SILOS
│   ├── viz/
│   │   └── map_html.py                # static SVG / Cytoscape.js
│   └── i18n/
│       ├── en/
│       └── es/
├── tests/
│   ├── unit/
│   ├── integration/
│   └── fixtures/
│       └── synthetic_bank/
├── examples/
│   ├── synthetic_bank/
│   └── quickstart/
├── tools/
│   ├── sign_release.sh
│   ├── gen_sbom.py
│   └── check_air_gap.sh
├── scripts/
│   └── run_tests.py                   # stdlib-only, no pytest required
├── .github/
│   ├── workflows/{ci.yml,release.yml}
│   └── ISSUE_TEMPLATE/
└── SETUP.bat                          # Windows deploy
```

---

## 6. The matching algorithm (concrete)

Per-column **content fingerprint** (no headers):

- `ctype` ∈ {email, phone_e164, nif_es, cif_es, iban, bic, datetime, date,
  amount, enum, id_strong, id_weak, name, address, free_text, boolean,
  numeric, iso_country, iso_currency, nif_pt, ein, unknown}.
- `dist_signature` = length-bucket histogram + prefix histogram +
  first-letter histogram + min/max length + min/max lexical +
  digit/alpha/space ratios.
- `n`, `n_null`, `n_uniq_estimate`, `lang`, `pii`.
- A sample of 8 redacted values for UI display.

Workers produce `CandidatePair(silo, asset, col, silo, asset, col,
[Evidence])` records. Each Evidence carries:
`worker_id`, `score`, `rationale`, `evidence_type` ∈ {IDENTIFIER,
DISTRIBUTION, EMBEDDING, TEMPORAL, FK_STRUCTURAL, LATERAL_2HOP,
FRAMEWORK_GUIDED, PATTERN}.

**Promotion rules:**

- Strong evidence (IDENTIFIER · LATERAL_2HOP · FRAMEWORK_GUIDED ·
  FK_STRUCTURAL) ≥ 1 ⇒ **MATCH**.
- Medium evidence (DISTRIBUTION · EMBEDDING · TEMPORAL · PATTERN) ≥ 2
  ⇒ **CANDIDATE_LIKELY**.
- A single-medium corroborated by SLM-1 referee ⇒ **CANDIDATE_LIKELY**
  (SLM weight 0.5).
- Otherwise ⇒ **NO** (kept in the evidence graph for auditability,
  filtered out of the user-facing review queue).

Two columns with the same header are not promoted unless an actual
worker produced evidence. The header is shown in the UI for readability
only.

---

## 7. The two SLMs

### SLM-1 — Interpreter

- **Model**: Mistral-7B-Instruct-v0.3 Q4_K_M (Mistral AI, France).
- **Licence**: Apache 2.0.
- **Role**: PII-class triage, ambiguous-pair arbitration, natural-language
  explanations in the UI, dbt / SQL / Cypher route generation.
- **Constraint**: never sole primary match-decision maker; never used
  to decide matches beyond what deterministic rules can decide.

### SLM-2 — Reasoner

- **Model**: DeepSeek-R1-Distill-Qwen-7B Q4_K_M (or any other EU-friendly
  reasoning model the user prefers; TBD).
- **Role**: drives the intake interview, ingests uploaded documents,
  produces the Knowledge Framework (YAML).
- **Constraint**: used only in `intake/`. Not used in production
  pipelines.

Both run via `llama-cpp-python` in-process. No external API. No daemon.
The user can swap either model with any GGUF in `silomap/slm/models/`.

If the user has no GPU: models run on CPU, first inference 5-15s,
steady state 3-8 t/s for SLM-1 and 2-5 t/s for SLM-2. Acceptable for
this kind of tool.

---

## 8. The Knowledge Framework (YAML)

Captured in the intake. The orchestrator's `FrameworkWorker` consumes
it; without it the orchestrator still works, just with less context.

```yaml
empresa:
  nombre: "..."
  sectores: [...]
  mercados: [...]
  empleados: N

procesos_negocio:
  - id: "alta_cliente"
    descripcion: "..."
    departamentos: [...]
    silos_implicados: [...]
    kpis: [...]

jerarquias:
  cliente: "cliente > cuenta > contrato > movimiento"

entidades_criticas:
  cliente:
    identificadores_esperados: [dni, cif, iban, email]
    forma_legal: "SL|SA|S.L.|Sociedad Limitada|..."

kpis:
  - nombre: "Tiempo medio de alta"
    formula: "fecha_alta - fecha_lead"
    silos: [crm, core_bancario]

categorias_especiales:
  - tipo: "RGPD-Art-9"
    descripcion: "Datos especialmente protegidos"
    tratamiento: "excluir"

exclusiones_explicitas:
  - "nominas"
  - "salud_laboral"

mapeo_departamentos:
  - nombre: "Compliance"
    silos: [kyc_provider, compliance_db]
    tracto: "Recibe KYC de Ventas, reporta a regulador"
```

The intake also includes a **business-model questionnaire** so the tool
can store the adopting organisation's revenue model (subscription /
transactional / project / hybrid). The open-source project's own
monetisation is *not* prescribed; it is the maintainer's call.

---

## 9. Output deliverables (the actual user-facing value)

Always produced:

- `id_crosswalk.csv` — `(source_silo, source_asset, source_col, ...)`
- `golden_records.csv` — entities with multi-silo provenance
- `translation_tables/{concept}.csv` — code mappings
- `validation_rules.yaml` — Great-Expectations-style expectations
- `temporal_windows.csv` — propagation lag histograms
- `fk_candidates.csv` — structural FK candidates

Code bundles (per destination):

- `dbt_project/` — full dbt project (sources · models · tests · docs)
- `federated_postgres.sql`, `federated_snowflake.sql`,
  `federated_bigquery.sql`, `federated_databricks.sql`,
  `federated_azure_synapse.sql`, `federated_redshift.sql`
- `neo4j.cypher` (KG of `:Entity`, `:SiloAsset`, `:Match`, `:Route`)
- `powerbi/.pbit` template (0.3)
- `tableau/.tds` (0.4)
- `looker/lookml/*.lkml` (0.4)
- `openmetadata_ingest.json`
- `great_expectations/expectations/*.json`
- `soda/checks.yaml`

Reports:

- `map.html` — interactive offline evidence graph
- `executive_summary.html` (0.2)
- `compliance_readiness.html` (0.2)

---

## 10. UI scope

### Mode A — Simple (steward)

Three screens: **map**, **results**, **review**.
Zero jerga técnica. Defaults that work. Progressive disclosure to Advanced.

### Mode B — Advanced (analyst / engineer)

Everything: tables, filters, YAML editor, audit log, API docs, CLI help.

### Stack

- Frontend: Next.js 15 + TypeScript + Shadcn/ui + Tailwind + Cytoscape.js
  (bundled locally, no CDN).
- Backend: FastAPI + Uvicorn.
- DB for the tool's own metadata: SQLite (single user) / PostgreSQL
  (enterprise).
- Auth: Keycloak self-hosted (on-prem) for enterprise; single-user
  password for default.
- Static map fallback: a self-contained HTML+SVG that needs no server.
- TUI: `textual` for terminal-first users.

---

## 11. Compliance posture (release 0.1 + roadmap)

| Concern        | 0.1 stance              | Future                                    |
|----------------|-------------------------|-------------------------------------------|
| RGPD           | checker + exclude list  | full DPIA generator                       |
| LOPDGDD        | overlap with RGPD       | Estatuto de los Trabajadores checks        |
| EU AI Act      | inference logging       | Annex IV technical file                   |
| ENS            | media controls          | alto-grade certification                  |
| ISO 27001      | readiness report        | certification                             |
| SOC 2          | readiness report        | type II                                   |
| Data residency | EU only                 | per-tenant configurable                   |
| DSAR           | deletion command        | cascade through evidence graph            |
| BCBS 239       | lineage + accountability | full audit trail                          |

The README says *"designed for"*, not *"certified to"* — until an
auditor has actually certified the system.

---

## 12. NOT in scope (be honest)

- Not an ETL, not a datalake, not a data warehouse, not a SaaS.
- Not a classic Stibo/Informatica-style MDM. We produce the
  *artefacts* an MDM consumes; we do not provide the 30-person
  steward-team workflow.
- Not a streaming system.
- Not a search engine for unstructured data. Documents are
  *provenance for the Knowledge Framework*, not a primary source.
- Not a data-quality monitoring tool. We propose rules; we do not
  scan user pipelines 24/7.
- Not an AI agent. SLMs assist; they do not act.

---

## 13. Anti-AI-slop rules (binding for every PR)

1. No undocumented feature claim — README, docs, `--help` must not list
   features that are not actually implemented. Partial features are
   labelled `experimental` or `partial`.
2. Every connector ships with at least one fixture test.
3. Every worker ships with at least one synthetic test that emits real
   evidence on the synthetic bank fixture. A worker that cannot
   demonstrate its evidence is moved to `experimental/`.
4. Every export ships with a verification command that confirms the
   artefact is valid.
5. Every SLM call site logs prompt + output + model version.
6. Every command refuses payroll data unless opted in explicitly.
7. CI runs with the network off; the build must succeed.
8. SBOM is generated on every release.
9. The success criterion is `make demo` against the synthetic bank,
   not marketing claims in the README.
10. If a stranger cloning the repo and running `make demo` does not
   get the experience the README describes, the README is wrong and
    the PR is rejected.

---

## 14. Release 0.1 sprint plan

| Sprint | Theme | Concrete deliverables |
| -------- | ------- | ----------------------- |
| 1 | Skeleton | repo · pyproject · CLI · SQLite/CSV/JSON/Parquet connectors (parquet via pyarrow) · synthetic bank fixture · 1 worker (Identifier) · naive orchestrator · CSV/Parquet exports · static map.html |
| 2 | Matching | Identifier · Distribution · Temporal · Lateral · Structural workers · evidence graph + promotion rules · demo produces 6 MATCH on the synthetic bank |
| 3 | Knowledge Framework | intake-form CLI · intake-chat (SLM-2 stub first) · document_loader · FrameworkWorker · SLM-1 Referee Worker · translation tables |
| 4 | More exports | sql_postgres / sql_duckdb · dbt_project · lookml · cypher · great_expectations · openmetadata |
| 5 | UI Simple mode | Next.js skeleton · FastAPI backend · 3 screens (map / results / review) · static fallback map.html embedded |
| 6 | UI Advanced + Compliance | 5 more screens · audit log UI · compliance dashboard · DPIA / DPA generator · air-gap detection · **release 0.1** |

---

## 15. Naming

The project's public name is intentionally **TBD** in this brief.
The user picks the name at their leisure. When chosen, replace
`[nombre-tbd]` across:

- `pyproject.toml` (`[project] name`)
- the package directory (rename `silomap-tbd/` → final name)
- import lines in `tests/`
- `LICENSE` header
- README tagline
- any external doc references

Pick a name that is short, memorable, SEO-friendly, and not already a
Python package on PyPI.

Some directions the user had in mind:

- `silomap` — clear, says what it does
- `meshgraph` — Data Mesh + Knowledge Graph
- `dataroads` — evocative of the "roads" metaphor
- `silo-router` — descriptive
- `fabric-finder` — emphasises the data-fabric output
- `orquesta-data` — plays on "orchestrator"

Whatever the user picks, do **not** let the name carry personal /
maintainer information into the public-facing artefacts.

---

## 16. First task — start here

When this brief is loaded into a fresh local session:

1. `mkdir -p silomap && cd silomap`
2. `git init`
3. Create `pyproject.toml` (the `[project]` block matches section 5).
4. Create the package skeleton in `silomap/` (use the placeholder name
   `silomap` until the user renames it).
5. Create the minimum viable CLI: `init`, `silo add`, `inspect`,
   `weave`, `export`, `map`, `demos`, `fixtures`, `check-air-gap`,
   `verify`.
6. Implement Sprint 1 deliverables: connectors (SQLite, CSV, JSON,
   Parquet), `IdentifierWorker`, naive orchestrator, CSV / Parquet
   exporters, synthetic bank fixture, **30 unit + integration tests
   that pass**, `make demo` end-to-end produces an `out/` directory
   with `id_crosswalk.csv`, `id_crosswalk.parquet`, `candidates.json`,
   and a self-contained `map.html` (offline SVG or Cytoscape).
7. Write a `Makefile` with `verify`, `test`, `demo`, `fixtures`,
   `clean`. `make verify` must be the canonical "is this release
   solid?" command. It must pass with a Python 3.11+ interpreter and
   no `pip install`.
8. Write `docs/CONVERSATION_LOG.md` capturing the project's DNA (the
   non-negotiables, the matching-by-content rule, the hard exclusions,
   the anti-AI-slop rules).
9. Add a `SETUP.bat` (Windows) and a `setup.sh` (POSIX) that deploy
   the project into a fresh folder and run `make verify`.
10. Wire CI (`.github/workflows/ci.yml`) to run `make verify` on every
    push, with the network restricted.

**Acceptance for Sprint 1**: a stranger with `git clone`, Python 3.11+,
and no internet can `make verify` and see the synthetic bank's six
silos wired together, six `MATCH` pairs produced by content evidence,
and the four output artefacts sitting in `out/`.

---

## 17. Communications style with the AI-coder session

- Be direct. "Add an `IdentifierWorker` that…" is preferable to "Could
  you maybe add some sort of identifier-matching thing?"
- When you spot a violation of the principles in §2, push back. If the
  user persists, follow them — but record the deviation in the audit
  log and in `docs/decisions/`.
- When writing tests, prefer concrete data from the synthetic bank
  fixture over toy examples.
- When in doubt about a connector or a worker, default to **stubbed
  interface + clean error message**, not to a fake-but-passing
  implementation. The anti-slop rules in §13 are binding.
- When the user asks "what's left?", read `docs/LOOSE_ENDS.md` and
  walk through it. Do not invent new features absent from the brief.

The brief is the source of truth. If a future sprint needs to amend
it, write an addendum rather than rewriting in place.

---

## 18. How to use this brief

1. Save this file in your project's `docs/MASTER_PROMPT.md`.
2. Open your local AI-coder session. Paste the entire brief into a
   fresh chat/system prompt.
3. Add at the top of the chat: *"Read /docs/MASTER_PROMPT.md as your
   full project context. Begin Sprint 1 as described in §16. Stop after
   `make verify` passes and report."*
4. Iterate from there.

When the brief needs to grow (a new worker, a new connector, a new
release target), append addenda to `docs/MASTER_PROMPT.md` rather than
letting drift accumulate in chat.

---

End of master prompt.
