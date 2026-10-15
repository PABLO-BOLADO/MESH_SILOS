# MESH_SILOS 0.8.45 — production hardening: lifecycle, identifiers, SBOM, profiling

Released: 2026-10-11 · EUPL-1.2 · <https://github.com/PABLO-BOLADO/MESH_SILOS>

This release is the result of a verification-driven production loop. Every
change below was driven by a measurement, and each one is pinned by a test
or a gate that fails if it regresses. Nothing user-facing breaks; the
product is measurably more correct, more honest about what it verifies,
and ~2× faster on large weaves.

The through-line is the project's own recurring defect: **a check that
gives green while measuring something other than what it claims.** Four of
the seven changes are exactly that shape.

---

## Install lifecycle is now proven end to end

`tools/_verify_wheel_install.py` builds wheel **and** sdist, installs into
an isolated venv outside the repository, and proves the whole path:
console script, UI present in `site-packages` (112 files), `check-air-gap`
refusal, `verify`, then `uninstall --dry-run` (deletes nothing) →
`uninstall --yes` (residue **0**) → `pip uninstall` (package and console
script gone), and finally installs the sdist. It also compares the wheel's
UI payload to the staged export **byte for byte**, not by file count.

It had been **red by construction**: its import check ran
`print(silos.__file__)` after the package was renamed to `mesh_silos`, so
the name was never imported and the check raised `NameError`. A release
gate that can only be red is a gate people stop running.

## Real-world identifiers are quoted, not refused

The SQLite connector used to **skip silently** any table whose name was
outside `[A-Za-z0-9_]`, on the premise that a legitimate table never needs
a space. Measured against Northwind, whose `Order Details` has one — the
premise is false and the effect was the one the old docstring forbade:
connected data vanished from the weave. The connector now **quotes**
identifiers (the SQL standard's own answer) through the canonical
`mesh_silos.fabric.identifiers.quote_identifier`; SQLAlchemy does the same
through its dialect's preparer (Postgres/SQLite double quotes, MySQL
backticks, MSSQL brackets). Measured: `northwind.db` registers **13
assets** where it registered 12, `Order Details` present and readable; a
name carrying `"` or a `; DROP TABLE` payload is read as inert data and
the statement never runs. `cloud.py`'s copy is deliberately unchanged —
its escaping is per-dialect and cannot be verified without a warehouse, so
it is not done blind.

## The SBOM understated the dependency closure

`gen_sbom.sh` carried its dependency list **by hand** and had drifted to
three (pyarrow, PyYAML, SQLAlchemy) while `[project.dependencies]` declares
ten — the FastAPI/uvicorn/pydantic server stack, argon2-cffi,
cryptography and openpyxl were all absent. The new `tools/gen_sbom.py`
derives the SBOM from `pyproject.toml`, so a new dependency appears
automatically and the two cannot disagree; a declared-but-absent
dependency is emitted as `"present": false` rather than dropped. It is
Python, not `.sh`, because this host has no POSIX shell.

## Python support is swept, not assumed

The classifiers and `requires-python` claim 3.11 through 3.14, and the CI
matrix meant to prove it has never executed here. `tools/_verify_all_pythons.py`
runs the whole suite on each: **1329 passed, 21 skipped, 2 xfailed on
3.11, 3.12, 3.13 and 3.14.**

## The weave got ~2× faster, and profiling told us where

cProfile over a 750 000-row weave put `builtins.sum` at the top with
**680 654 calls** — three independent passes over every *character* of
every value in `signature_from_values`. Counting once with
`Counter.update` and summing the distinct-character table halves the wall
time (4.68 s → 2.36 s, 29 → 57 pairs/s) with identical signatures.
`builtins.sum` and `signature_from_values` drop out of the hot list.

## Extras verified; one measured fact recorded

`tools/_verify_extras_matrix.py` installs and probes base, `[pdf]`,
`[ocr]` and `[dev]` in clean venvs (ocr degrades with a reported reason:
no Tesseract binary). `[llm]`, `[train]`, `[cloud]` and `[all]` are
documented with their measured reasons rather than skipped silently —
`[cloud]`, measured, does not install within 30 minutes on this host.

## Smaller correctness fixes

* **`Retry-After`** is now emitted on the `/auth/token` 429 exactly as on
  the write-rate-limit 429 (RFC 6585), from the same `retry_after` detail.
* **Unpinned API secret** logs one actionable WARNING on first use, so an
  operator who never polls `/healthz/deep` still learns their tokens will
  die on restart.
* The `test_outputs.py` "3.11 flake" is **not** 3.11-specific: it
  reproduced on 3.14 under temp-directory load, confirming the residual's
  own reading. The fix is confined to the tests' cleanup; no assertion
  changed.

---

## Residuals, stated plainly

* No `docker build` execution here (the engine does not start on this
  host); documented in `docs/LOOSE_ENDS.md`.
* No GitHub Actions run (no Linux runner available locally); the workflow
  YAML parses and its steps match `tools/ci.py`.
* No TestPyPI upload (needs credentials and network the operator holds).
* `cloud.py`'s identifier guard still rejects rather than quotes, pending
  a warehouse to verify per-dialect escaping against.
* No external auditor; the compliance documents say so themselves.

Run it: `pip install "mesh-silos[all]"`. Verify it:
`python -m mesh_silos verify --out-dir out`.
