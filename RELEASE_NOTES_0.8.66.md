# MESH_SILOS 0.8.66 — export and verify now write the same sixteen artefacts

Released: 2026-10-16 · EUPL-1.2 · <https://github.com/PABLO-BOLADO/MESH_SILOS>

A deep audit of the whole program, prompted by two questions: **does it really
work without Docker**, and **are all the technical debts closed with no stubs
left?**

The Docker answer is yes, and it is now enforced by a test rather than asserted
in prose. The stub answer was *nearly*: one broken export and one genuine
unimplemented path were still there.

---

## The headline: the command the README recommends was missing the DPIA

`cmd_export`'s docstring said: "*Running `export` then `inspect` gave you a
different artefact set than `verify` ... Both paths now render the same set from
the same source.*"

The first half was true. The second had not been true since v0.7.1.

| command | artefacts written |
| --- | --- |
| `mesh_silos verify` | **16** |
| `mesh_silos export` | **10** |

The six-file gap was the compliance bundle — **DPIA, DPA, EU AI Act Annex IV,
ENS readiness** — plus the checksum manifest. Nothing tested the claim, so it
survived seven versions.

**Why that was worse than a missing file usually is.** `verify` is the one
command that ignores your silos: it builds the bundled synthetic bank and weaves
*that*. So the only way to obtain a DPIA was to run it against a fixture, and no
command produced one about the data you had actually registered. For a product
whose headline output is a DPIA, that is the difference between a demo and the
thing — contracting parties appear in a DPA, endpoints in an Annex IV.

The fix is not "add three calls to `cmd_export`". It is one definition of the
artefact set that every entry point uses, plus a test that runs both commands and
compares what lands on disk:

```
mesh_silos/outputs/artefact_set.py               ← the one definition
tests/integration/test_artefact_set_parity.py    ← the test that holds it
```

The parts that legitimately differ are declared as data (`VERIFY_ONLY` — the
append-only signed audit log, `weave.json`, the run-owned `declared_keys.csv`),
and the test asserts the *difference equals the declaration* rather than
trusting it.

## Three more defects fell out of the same audit

**The DPIA reported withheld pairs as structural zeros.** The generators count
`EXCLUDED` and `REDUCED` promotions in the list they are handed, and both
commands handed them the *promoted* subset — from which those two are excluded by
definition. So a DPIA printed `EXCLUDED=0` and "0 pair(s) excluded this run"
while a payroll column had been detected and withheld. In the register whose
premise is that every number it prints is measured.

Checked before changing it, rather than assumed: the generators read only
promotion counts and silo names off the pairs, and no `.column` access appears
anywhere in `generators.py`. So passing the full list does not weaken the Art. 9
rule — a REDUCED pair's column *header* is the sensitive signal, and no header is
emitted.

**The compliance documents were not attributable to anyone.** The DPA shipped
`Controller: __TODO__: controller name` and the DPIA shipped `Project: default`,
with no flag for either. `Project: default` is the same defect wearing a
friendlier face: you cannot tell "a project called default" from "no name was
supplied". Both are unmistakable markers now, and settable:

```bash
mesh_silos export --controller "ACME Bank SA" --project-name "Fusion ES/PT"
```

A DPA that invents a Controller forges the document whose only function is to
record who the parties are.

**A manifest that could not have covered what it is for.** The first draft of the
fix hashed the compliance documents into `artefacts.sha256`. The manifest then
differed on every run — self-defeating for a chain of custody whose job is to
prove the set is unchanged. The rule (the audit log and the compliance bundle
embed a generation timestamp, so they are never hashed) existed only *inside a
test file*. It is now `NOT_HASHED` / `NOT_IN_MANIFEST` in the product code,
because a rule only a test knows is a rule the next person writing code instead
of tests will break.

## "No stubs" is now a gate, not a sentence

`CONTRIBUTING.md` has said *ningún stub; todo funcional* for several versions,
and nothing checked it. It cannot be checked by grep: the correct way to write a
template-method hook is `raise NotImplementedError`, and the correct body for a
`Protocol` method is `...`. A checker that flags those is one people disable —
which is how a real stub survives beside a loud false positive.

`tools/_audit_stubs.py` walks the AST and classifies by **reachability**:

```
python tools/_audit_stubs.py --all
```

| category | meaning | fatal? |
| --- | --- | --- |
| `dead-end` | empty body, nothing anywhere overrides it | **yes** |
| `phantom-export` | a name in `__all__` the module does not define | **yes** |
| `empty-module` | a module with a docstring and nothing else | **yes** |
| `todo-placeholder` | a fill-me-in value with no reasoned exception | **yes** |
| `interface` | `Protocol` method, or a hook a subclass implements | no |
| `documented-placeholder` | deliberate, with the reason beside it | no |

Its first run found **four phantom exports**: `mesh_silos/backend/__init__.py`
listed `app`, `auth`, `state` and `jobs` in `__all__` while importing only
`errors`, so `from mesh_silos.backend import *` raised `AttributeError` on all
four. Plain `from mesh_silos.backend import app` still worked, because the import
system falls back to loading a submodule — which is why nothing had caught it.
They resolve on first access now (PEP 562), so `__all__` is accurate without
importing the FastAPI app merely by touching the package.

## Docker: not required, and now provably so

The documentation said it twice and nothing pinned it.
`tests/unit/test_no_container_runtime_required.py` now walks the AST for any
executed call whose literal argv names a container runtime, asserts shipped code
never gates on one being present, and asserts no test is skipped because a daemon
is absent.

`Dockerfile` and `docker-compose.yml` still ship, and that is not in tension with
any of this: they are one optional way to deploy the server, and
`tools/_verify_real_db_engines.py` carries a `docker run` recipe because a real
Postgres and a real MySQL are how that check is run. **A recipe a human follows
is fine; a subprocess call is not.**

Measured on this machine, which has no container runtime at all: the suite, the
CLI, `verify`, `export` and the frontend gate all pass.

## Also in this release

- **Citations re-anchored** (eight of them) after the audit moved lines. Two were
  also *wrong*, not merely stale: `artefact_manifest` pointed at variables inside
  `cmd_uninstall` that name nothing about a manifest, and the manual override
  designed to catch that was keyed on a line the claim no longer cited — so it
  never applied while reading as a hand-checked anchor. Removed.
- **One claim corrected**: "the exporters only ever receive the promoted
  subset ... so `REDUCED` pairs never reach an artefact" is no longer literally
  true once the compliance documents receive the full list. It now says what
  happens: no header is emitted, only counts.
- **`docs/ARCHITECTURE.md` §8.15** added, recording the artefact-set finding. The
  audit was of the program, not of the document, so the section did not list it.
- §8.1, 8.2, 8.5, 8.7, 8.10, 8.11, 8.12, 8.13 and 8.14 re-checked against the
  tree rather than trusted from the text; all closed or honest notes.

## Verification

- **Suite:** 1739 collected; **1717 passed, 20 skipped, 2 xfailed**, 536 subtests.
- **Gates:** ruff clean, secrets clean, bandit clean at medium+, CSP strict at 15
  hashes with 0 blocked inline scripts, `build_ui.py --check` OK, UI smoke OK,
  frontend gate PASS, stub audit clean (0 dead ends, 0 phantom exports), weave
  budget PASS.
- **Measured, not asserted:** `export` and `verify` compared artefact-by-artefact
  on real runs; the DPIA's structural-zero defect reproduced and then shown
  fixed; `from mesh_silos.backend import *` failing before the fix and resolving
  after it.

## Still open, stated plainly

- **Cloud connectors remain implemented, not verified** (§8.11): Snowflake,
  BigQuery and Databricks are exercised against recording fakes, not a real
  warehouse.
- **The signature cache writes cleartext values** when a caller opts in
  (`cache_path` defaults to `None`, and `use_cache` is also required).
- **No embedding model ships**, and none is installed by any extra. Connecting
  one is now a single `set_backend()` call rather than a redesign.
- **`derive_truth_from_evidence` is still circular**, and still the only option
  for a dataset that ships no declared truth. Its docstring says so; a deployment
  with a real key relationship can supply one via `load_ground_truth(path)`.
- **Docker, PyInstaller and the isolated wheel-install paths were not executed**
  here — this machine has no daemon. Their string-level updates are reviewed but
  **edited, not executed**.
