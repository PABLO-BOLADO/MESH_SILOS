# silomap — User Guide (Sprint 1)

## What `silomap` does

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
writes the four artefacts under `out/`, and verifies the chain of
custody.

## CLI

```
silomap init                    # create a project (silomap/silos.json)
silomap silo add <uri>         # register a silo (path or URI)
silomap inspect <uri>          # show assets + columns of a silo
silomap weave                  # run the orchestrator
silomap export                 # CSV + Parquet + JSON from weave.json
silomap map                    # render map.html
silomap fixtures               # build the synthetic bank fixture
silomap check-air-gap          # verify outbound sockets are blocked
silomap verify                 # end-to-end check
```

`silomap` refuses outbound network connections by default.
Set `SILOMAP_ALLOW_NETWORK=1` in your own tooling (not in silomap)
if you really need to disable the guard for testing.

## Outputs

* `out/id_crosswalk.csv` — promoted match pairs
* `out/id_crosswalk.parquet` — same, in Parquet
* `out/candidates.json` — full evidence graph
* `out/map.html` — self-contained interactive SVG map

## Payroll / GDPR Art. 9

`silomap` refuses payroll data. If a column header matches the
`EXCLUDED_PATTERNS` catalogue, the orchestrator emits an `EXCLUSION`
evidence and the pair is `EXCLUDED`. GDPR Art. 9 columns are reduced
to pseudonymised statistics.

The `--allow-payroll` switch does **not** exist yet — adding it is
a 0.2 task that ships with the audit-log signer.