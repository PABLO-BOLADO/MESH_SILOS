# silos — User Guide (Sprint 1)

## What `silos_mesh` does

It reads your silos (read-only), decides which columns mean the
same thing across silos (by content, not by header), and produces a
*virtual* mapping plus code-table crosswalks.

It never writes to your data. It never moves it. It never executes
anything in your infrastructure.

## Quickstart

```bash
make verify     # canonical: tests + demo + air-gap check
```

This builds the synthetic bank's six silos, runs the orchestrator,
writes the artefacts under `out/`, and verifies the chain of
custody. Measured on 0.8.37: **363 candidate pairs, 23 promoted to
`MATCH`, 517 evidence records, and 10 artefacts plus `artefacts.sha256`**
(and `audit.jsonl`, which is not byte-reproducible between runs).

## CLI

```
silos_mesh init                    # create a project (silos_mesh/silos.json)
silos_mesh silo add <uri>         # register a silo (path or URI)
silos_mesh inspect <uri>          # show assets + columns of a silo
silos_mesh weave                  # run the orchestrator
silos_mesh export                 # CSV + Parquet + JSON from weave.json
silos_mesh map                    # render map.html
silos_mesh fixtures               # build the synthetic bank fixture
silos_mesh check-air-gap          # verify outbound sockets are blocked
silos_mesh verify                 # end-to-end check
```

`silos_mesh` refuses outbound network connections by default.
Set `SILOS_ALLOW_NETWORK=1` in your own tooling (not in silos)
if you really need to disable the guard for testing. The casing is
exact — the guard reads `SILOS_ALLOW_NETWORK` and nothing else.

## Outputs

* `out/id_crosswalk.csv` — promoted match pairs
* `out/id_crosswalk.parquet` — same, in Parquet
* `out/weave.json` — the evidence graph (promotion counts, `pair_count`)
* `out/golden_records.csv`, `out/fk_candidates.csv`, `out/temporal_windows.csv`
* `out/validation_rules.yaml`
* `out/map.html`, `out/executive_summary.html`, `out/compliance_readiness.html`
* `out/artefacts.sha256` — the chain-of-custody manifest

There is no `out/candidates.json`: the evidence graph is `weave.json`.

## Payroll / GDPR Art. 9

`silos_mesh` refuses payroll data. If a column header matches the
`EXCLUDED_PATTERNS` catalogue, the orchestrator emits an `EXCLUSION`
evidence and the pair is `EXCLUDED`. GDPR Art. 9 columns are reduced
to pseudonymised statistics.

The `--allow-payroll` switch does **not** exist yet — adding it is
a 0.2 task that ships with the audit-log signer.