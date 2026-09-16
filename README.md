# SILOS

> Local-first virtual silo mapping for multinational midsize companies.

SILOS is a 100% local, 100% offline CLI + thin web UI that reads your
internal silos (databases, Excel, CSV, JSON, Parquet, PDFs, Word docs,
datalakes via federation) and produces a *virtual* mapping — joins,
hierarchies, translation tables, validation rules, golden records —
exported as CSV / Parquet / SQL / dbt / Neo4j / Power BI / Tableau /
Looker artefacts.

**It never materialises data. It never executes anything in your
infrastructure. It never phones home.**

This package is the Sprint 1 bootstrap of the
[master prompt](docs/MASTER_PROMPT.md). It was first published with
the placeholder name `silomap`; the project was renamed to **SILOS**
at release time.

## EU-first compliance posture

SILOS is *designed for* — not yet certified to:

* **RGPD** + **LOPDGDD**
* **EU AI Act** — every SLM inference is logged with input hash,
  prompt, output, model version, decision impact
* **ENS-media** controls; **ENS-alto** is future work
* Payroll data is **hard-excluded** by default
* GDPR Art. 9 special categories are detected, reduced to pseudonymised
  statistics, and refused otherwise

## Installation

```bash
git clone https://github.com/PABLO-BOLADO/SILOS
cd SILOS

# (optional) create a venv with uv (recommended) or stdlib venv
uv venv
uv pip install pyarrow pyyaml

# Run the canonical verify
make verify
```

On Windows you can use the bootstrap script:

```bat
SETUP.bat
```

## Quickstart

```bash
make fixtures
silomap verify --out-dir out

# Open the offline evidence map.
xdg-open out/map.html   # or just open the file in your browser
```

Artefacts under `out/`:

* `id_crosswalk.csv` — the promoted match pairs
* `id_crosswalk.parquet` — same, in Parquet
* `candidates.json` — full evidence graph (all promotions)
* `map.html` — self-contained interactive SVG
* `weave.json` — the orchestrator's intermediate output
* `artefacts.sha256` — chain-of-custody for everything above

## Architecture (Sprint 1)

```
connectors ─▶ profilers ─▶ workers ─▶ orchestrator ─▶ exports
                (content)  (Identifier)    (parallel)
```

* `silos/connectors/` — SQLite (read-only), CSV, JSON, Parquet.
  Adding a connector is a 30-line job.
* `silos/profilers/` — content-derived `CType`, `DistSignature`,
  PII / GDPR Art. 9 detection.
* `silos/matching/workers/identifier_worker.py` — the only worker
  in Sprint 1; promotes pairs sharing a strong CType.
* `silos/matching/orchestrator.py` — naive parallel orchestrator,
  thread-pooled.
* `silos/outputs/` — CSV / Parquet / JSON exporters.
* `silos/viz/map_html.py` — self-contained interactive SVG.

## CLI

```
silos init                       # create a project (silos/silos.json)
silos silo add <uri>            # register a silo (path or URI)
silos inspect <uri>             # show assets + columns of a silo
silos weave                     # run the orchestrator
silos export                    # CSV + Parquet + JSON from weave.json
silos map                       # render map.html
silos fixtures                  # build the synthetic bank fixture
silos check-air-gap             # verify outbound sockets are blocked
silos verify                    # end-to-end check
```

SILOS refuses outbound network connections by default.
Set `SILOS_ALLOW_NETWORK=1` in your own tooling (not in SILOS)
if you really need to disable the guard for testing.

## Roadmap

See [`docs/MASTER_PROMPT.md`](docs/MASTER_PROMPT.md) §14 for the
release plan. Sprint 1 ships the bootstrap. Sprint 2 adds the
distribution / temporal / structural / lateral workers. Sprint 3
introduces the Knowledge Framework and the two SLMs.

## Licence

EUPL-1.2 — see [`LICENSE`](LICENSE).