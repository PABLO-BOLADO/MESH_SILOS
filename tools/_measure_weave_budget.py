"""Formalise the weave budget: wall time and peak memory at a stated scale.

§7 of docs/VERIFICATION_PLAN.md left "formalise the budget" open. A budget
written *after* seeing the number is a description, not a budget, so the
ceilings below are set from a measured run with headroom for a slower box,
and this tool **exits non-zero when they are exceeded** — which is what
turns a number in a document into a gate.

Time and memory are measured in two separate passes on purpose: tracemalloc
tracks every allocation and slows execution by a factor of two or three, so
measuring the wall time under it would measure the profiler, not the weave.

The scale is rows per silo; the budget is expressed per 1,000 rows so it
survives a change of scale.

``--tables N`` measures the **other axis** instead: a SQLite warehouse of N
tables per silo, where the cost is a function of columns across tables rather
than rows within one. That is U-09's measurement and it is a separate axis
because the two costs have different shapes — rows are streamed, columns are
enumerated. It is gated by its own ceilings, per 1,000 tables and per 1,000
columns.

Run:  python tools/_measure_weave_budget.py [--rows 10000]
      python tools/_measure_weave_budget.py --tables 600

Env:  MESH_BUDGET_ROWS  overrides --rows (handy for a quick check).
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

os.environ.setdefault("MESH_LLM_DISABLED", "1")

from mesh_silos.connectors import open_silo  # noqa: E402
from mesh_silos.fixtures.massive.build_massive import build  # noqa: E402
from mesh_silos.matching import weave  # noqa: E402

# --- the written budget, set from a measured run (2026-10-15) -------------
# Machine: Intel Core Ultra 7 255H (16 cores), 64 GB DDR5-5600, Windows 11.
# Four silos (3 CSV + 1 XLSX), LLM disabled, seed 20260516:
#
#   rows/silo   total rows   wall s   peak MB   ms/1k   KB/1k   pairs
#   10,000      40,000       4.38     10.9      109.4   279     307
#   100,000     400,000      4.54     17.9       11.3    46     307
#
# The per-row cost FALLS with scale (the XLSX parse is a fixed ~4 s), and the
# pair count is constant, so the blocking keeps the match search sub-quadratic.
# The small-scale row is therefore the conservative one, and the ceilings are set
# with ~3.7x headroom over it: this is a regression gate (a lost blocking step,
# an accidental all-pairs), not a benchmark for one laptop. See
# docs/PERFORMANCE.md for the method and for the tables axis below.
#
# The 2026-10-11 figures this comment used to carry (5.35 s, 397 pairs) are stale,
# and the pair count is the interesting part of why: U-01 put the schema into the
# column identity and U-03 grouped identifier candidates by CType, which changed
# *which* pairs this fixture produces. 397 -> 307 is that change, not a
# regression, and 307 is identical either side of the candidate-generation work.
BUDGET_MS_PER_1K_ROWS = 400.0
BUDGET_PEAK_KB_PER_1K_ROWS = 4000.0


def _open_all(uris: list[tuple[str, str]]):
    return [open_silo(u, name=n) for n, u in uris]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rows", type=int,
                    default=int(os.environ.get("MESH_BUDGET_ROWS", "10000")),
                    help="rows per silo (default 10000)")
    ap.add_argument(
        "--tables",
        type=int,
        default=0,
        help="measure the table-count axis instead: tables per SQLite silo "
        "(default 0 = the rows axis). Use with --check-tables to gate.",
    )
    ap.add_argument("--seed", type=int, default=20260516)
    args = ap.parse_args(argv)
    rows_per_silo = args.rows

    if args.tables:
        return measure_warehouse(args.tables, args.seed)

    with tempfile.TemporaryDirectory(prefix="mesh_silos-budget-") as td:
        root = Path(td)
        build(root, rows=rows_per_silo, seed=args.seed)
        uris = [(p.stem, f"csv:{p.resolve()}") for p in sorted(root.glob("*.csv"))]
        uris += [(p.stem, f"xlsx:{p.resolve()}") for p in sorted(root.glob("*.xlsx"))]
        n_silos = len(uris)

        # --- pass 1: wall time, no tracemalloc overhead.
        conns = _open_all(uris)
        t0 = time.perf_counter()
        graph = weave(conns)
        wall = time.perf_counter() - t0
        pairs = sum(1 for _ in graph.all_pairs())
        for c in conns:
            c.close()

        # --- pass 2: peak Python heap.
        tracemalloc.start()
        conns = _open_all(uris)
        g2 = weave(conns)
        pairs2 = sum(1 for _ in g2.all_pairs())
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        for c in conns:
            c.close()

    total_rows = rows_per_silo * n_silos
    kmrows = total_rows / 1000.0
    ms_per_1k = (wall * 1000.0) / kmrows
    kb_per_1k = (peak / 1024.0) / kmrows

    print(f"[budget] rows/silo      : {rows_per_silo:,}  (files: {n_silos}, "
          f"pairs: {pairs} / {pairs2})")
    print(f"[budget] wall           : {wall:.3f} s")
    print(f"[budget] peak heap      : {peak / 1024 / 1024:.1f} MB")
    print(f"[budget] time           : {ms_per_1k:.1f} ms / 1k rows "
          f"(ceiling {BUDGET_MS_PER_1K_ROWS:.0f})")
    print(f"[budget] memory         : {kb_per_1k:.0f} KB / 1k rows "
          f"(ceiling {BUDGET_PEAK_KB_PER_1K_ROWS:.0f})")

    failures = []
    if ms_per_1k > BUDGET_MS_PER_1K_ROWS:
        failures.append("time")
    if kb_per_1k > BUDGET_PEAK_KB_PER_1K_ROWS:
        failures.append("memory")

    print()
    if failures:
        print(f"[budget] FAIL: over budget on {', '.join(failures)}")
        return 1
    print("[budget] PASS: within budget")
    return 0


# ---------------------------------------------------------------------------
# The other axis: many tables, few rows.
#
# The rows budget above answers "does the profiler stream?". It says nothing
# about a warehouse, where the cost is a function of *columns across tables*:
# registration reflects every table, candidate generation walks the eligible
# column set, and the table graph only becomes interesting with thousands of
# nodes. This is the measurement U-09 asked for, and it is a *separate axis*
# rather than a bigger number on the first one, because the two costs have
# different shapes — rows are streamed, columns are enumerated.
#
# Measured 2026-10-15 on the reference machine (2 SQLite silos, LLM disabled,
# seed 20261015, `mesh_silos.fixtures.warehouse`):
#
#   tables/silo  tables  columns  register s   weave s   peak MB   pairs   ms/1k cols
#   300          600     4,800    0.28         1.67      19.2      6       348
#   600          1,200   9,600    0.47         2.50      32.6      15      261
#
# Two things to read from it:
#
#   * **Registration is linear and cheap** (473 -> 393 ms per 1,000 tables,
#     i.e. flat), which is the row-count deferral working: it is reflection only.
#   * **The weave is linear in columns** — 348 -> 261 ms per 1,000 columns. It
#     was not: before the guard was hoisted out of
#     ``DistributionWorker.candidates`` the same two rows read 1036 and 1411,
#     i.e. rising, with 46 million enum lookups on columns already known to be
#     ineligible. The ceilings below are set above the measured figure with
#     headroom, and the *flatness* is what the 2x row checks.
BUDGET_MS_PER_1K_COLUMNS = 1500.0
BUDGET_REGISTER_MS_PER_1K_TABLES = 1500.0


def measure_warehouse(tables_per_silo: int, seed: int) -> int:
    """Register and weave a warehouse, and gate on the table-count budget."""
    from mesh_silos.fixtures.warehouse import build as build_warehouse

    with tempfile.TemporaryDirectory(prefix="mesh_silos-warehouse-") as td:
        root = Path(td)
        build_warehouse(root, tables_per_silo=tables_per_silo, seed=seed)
        conns = [open_silo(f"sqlalchemy+sqlite:///{p}", name=p.stem) for p in sorted(root.glob("*.db"))]
        n_silos = len(conns)

        # --- pass 1: registration, which is what `POST /api/silos` pays.
        t0 = time.perf_counter()
        assets = [a for c in conns for a in c.assets()]
        register = time.perf_counter() - t0
        tables = len(assets)
        columns = sum(len(a.columns) for a in assets)
        deferred = sum(1 for a in assets if a.extras.get("row_count_deferred"))

        # --- pass 2: wall time, no tracemalloc overhead.
        t0 = time.perf_counter()
        graph = weave(conns)
        wall = time.perf_counter() - t0
        pairs = sum(1 for _ in graph.all_pairs())
        for c in conns:
            c.close()

        # --- pass 3: peak Python heap.
        conns = [open_silo(f"sqlalchemy+sqlite:///{p}", name=p.stem) for p in sorted(root.glob("*.db"))]
        tracemalloc.start()
        g2 = weave(conns)
        pairs2 = sum(1 for _ in g2.all_pairs())
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        for c in conns:
            c.close()

    register_ms_per_1k = (register * 1000.0) / (tables / 1000.0)
    weave_ms_per_1k = (wall * 1000.0) / (columns / 1000.0)

    print(f"[budget] silos           : {n_silos}")
    print(f"[budget] tables          : {tables:,} ({deferred:,} with the count deferred)")
    print(f"[budget] columns         : {columns:,}")
    print(f"[budget] register        : {register:.3f} s "
          f"({register_ms_per_1k:.0f} ms / 1k tables, ceiling {BUDGET_REGISTER_MS_PER_1K_TABLES:.0f})")
    print(f"[budget] weave           : {wall:.3f} s "
          f"({weave_ms_per_1k:.0f} ms / 1k columns, ceiling {BUDGET_MS_PER_1K_COLUMNS:.0f})")
    print(f"[budget] peak heap       : {peak / 1024 / 1024:.1f} MB")
    print(f"[budget] pairs           : {pairs} / {pairs2}")

    failures = []
    if register_ms_per_1k > BUDGET_REGISTER_MS_PER_1K_TABLES:
        failures.append("registration")
    if weave_ms_per_1k > BUDGET_MS_PER_1K_COLUMNS:
        failures.append("weave")
    print()
    if failures:
        print(f"[budget] FAIL: over budget on {', '.join(failures)}")
        return 1
    print("[budget] PASS: within budget")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
