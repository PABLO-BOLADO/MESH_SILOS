# MESH_SILOS — Conversation Log (Project DNA)

> **This is not a transcript.** It captures the non-negotiables, the
> matching-by-content rule, the hard exclusions, the anti-AI-slop
> rules, and the rationale behind the architecture choices.
> Whenever the design is questioned, this is the first file to read.

## Origin

`mesh_silos` is a 100% local, 100% offline tool for multinational
midsize companies that need to consolidate reporting across dozens
of internal silos — without buying a datalake, running a multi-year
MDM project, or moving any data.

## Non-negotiables (master prompt §2)

1. **Local-first.** All execution on the user's machine or on-prem.
   No outbound network calls after install.
2. **Read-only on user data.** The tool never writes to user silos.
3. **No migration by default.** Logical mappings only. Materialisation
   is opt-in, per output.
4. **Match by content, not by column name.** Headers are at most a
   weak signal. Primary evidence is the *content* of values.
5. **Deterministic orchestrator, SLM as arbiter.** SLMs adjudicate
   ambiguous pairs the rules cannot decide.
6. **Never payroll.** Nóminas, salario, IRPF, mutua, finiquito,
   cotización, afiliación sindical, salud laboral, sanciones
   disciplinarias — hard-excluded. Detected and refused.
7. **GDPR special categories explicit.** Health, ideology, sexual
   orientation, biometric, criminal records, racial / ethnic origin —
   detected by column-name + content and refused or reduced.
8. **EU AI Act transparency.** Every SLM inference is logged.
9. **No telemetry.** No analytics, no crash reports, no auto-update.
10. **Verifiable chain of custody.** Every artefact has SHA-256 of
    its inputs and outputs.
11. **Auditor-first.** Every match decision has an explanation a
    non-technical compliance officer can read.
12. **The user owns everything.** Documents uploaded, the resulting
    Knowledge Framework, audit log, embeddings cache, fine-tuned
    model — encrypted, can be wiped with one command.

## The matching-by-content rule

The single most important architectural rule. It is implemented in
`mesh_silos/profilers/schema.py` and exercised by
`mesh_silos/matching/workers/identifier_worker.py`.

Two columns with the same header name are **never** promoted to
`MATCH` on the strength of that header alone. Promotion requires
deterministic, content-derived evidence:

* `IDENTIFIER` evidence: both columns classify to the same strong
  `CType` (`EMAIL`, `PHONE_E164`, `NIF_ES`, `NIF_PT`, `CIF_ES`,
  `IBAN`, `BIC`, `EIN`, `ID_STRONG`) by content.
* Cross-country exception: `NIF_ES` ↔ `NIF_PT` is allowed because
  the formats differ but the role is identical.

Strong evidence ≥ 1 ⇒ `MATCH`. Two medium evidences ⇒
`CANDIDATE_LIKELY`. Anything else ⇒ `NO`. **EXCLUSION evidence
(payroll hit) and SPECIAL evidence (GDPR Art. 9) take precedence**
over MATCH — see `CandidatePair.promotion()` in `mesh_silos/core.py`.

## Hard exclusions

Defined in `mesh_silos/core.py`:

```python
EXCLUDED_PATTERNS = (
    "nomina",
    "nómina",
    "nomina_",
    "salario",
    "salary",
    "sueldo",
    "wage",
    "irpf",
    "mutua",
    "mutual",
    "finiquito",
    "settlement",
    "severance",
    "cotizacion",
    "cotización",
    "contribution",
    "afiliacion_sindical",
    "union_affiliation",
    "salud_laboral",
    "occupational_health",
    "sancion_disciplinaria",
    "disciplinary_action",
    "afiliacion",
    "afiliación",
    "trabajador",
    "empleado_rrhh",
)
```

A column whose header matches any of these is flagged `PAYROLL` and
the orchestrator emits an `EXCLUSION` evidence. `promotion()` then
returns `EXCLUDED`, regardless of any matching structural evidence.

GDPR Art. 9 special-category patterns are similarly defined and
result in `REDUCED` promotion.

## Anti-AI-slop rules (master prompt §13, binding)

1. No undocumented feature claim. `README`, docs, `--help` must not
   list features that aren't implemented. Partial features are
   labelled `experimental` or `partial`.
2. Every connector ships with at least one fixture test.
3. Every worker ships with at least one synthetic test that emits
   real evidence on the synthetic bank fixture. A worker that
   cannot demonstrate its evidence is moved to `experimental/`.
4. Every export ships with a verification command.
5. Every SLM call site logs prompt + output + model version.
6. Every command refuses payroll data unless opted in explicitly.
7. CI runs with the network off; the build must succeed.
8. SBOM is generated on every release.
9. The success criterion is `make verify` against the synthetic
   bank, not marketing claims in the README.
10. If a stranger cloning the repo and running `make verify` does
    not get the experience the README describes, the README is
    wrong and the PR is rejected.

## Architecture decisions

* **Stdlib-only test runner.** `scripts/run_tests.py` uses
  `unittest`. We deliberately avoid pytest as a hard requirement
  because the master prompt requires `make verify` to pass with
  Python 3.11+ and no `pip install`. Developers may install pytest
  locally if they want richer reporting.
* **Self-contained map.html.** The Sprint 1 viz is a hand-rolled
  SVG. Cytoscape.js ships bundled in Sprint 5.
* **No on-disk side effects in connectors.** Every connector opens
  the source file in `mode=ro` (SQLite) or short-lived per-call
  file handles (CSV / JSON / Parquet). The orchestrator never
  materialises data.
* **PII detected from header + content.** A bare content type of
  `EMAIL` is `MEDIUM`. A column whose header matches
  `EXCLUDED_PATTERNS` is `PAYROLL` regardless of content.

## Sprint 1 acceptance

A stranger with `git clone`, Python 3.11+ and no internet can
`make verify` and see:

1. The synthetic bank's six silos wired together.
2. ≥6 `MATCH` pairs produced by content evidence.
3. The artefacts (`id_crosswalk.csv`, `id_crosswalk.parquet`,
   `weave.json`, `map.html`) sitting under `out/`.
4. A `artefacts.sha256` chain-of-custody file.

`make verify` is the source of truth. If it doesn't pass, the PR
doesn't ship.