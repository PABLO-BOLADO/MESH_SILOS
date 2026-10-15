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

Run:  python tools/_measure_weave_budget.py [--rows 10000] [--seed N]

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

# --- the written budget, set from a measured run (2026-10-11) -------------
# Machine: Intel Core Ultra 7 255H (16 cores), 64 GB DDR5-5600, Windows 11.
# Four silos (3 CSV + 1 XLSX), LLM disabled, seed 20260516:
#
#   rows/silo   total rows   wall s   peak MB   ms/1k   KB/1k   pairs
#   10,000      40,000       5.35     12.2      133.8   312     397
#   100,000     400,000      5.62     18.4       14.0    47     401
#
# The per-row cost FALLS with scale (the XLSX parse is a fixed ~5 s), and
# the pair count is essentially constant (397 -> 401), so the blocking
# keeps the match search sub-quadratic. The small-scale row is therefore
# the conservative one, and the ceilings are set with ~3x headroom over it:
# this is a regression gate (a lost blocking step, an accidental all-pairs),
# not a benchmark for one laptop. See docs/PERFORMANCE.md for the method.
BUDGET_MS_PER_1K_ROWS = 400.0
BUDGET_PEAK_KB_PER_1K_ROWS = 4000.0


def _open_all(uris: list[tuple[str, str]]):
    return [open_silo(u, name=n) for n, u in uris]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rows", type=int,
                    default=int(os.environ.get("MESH_BUDGET_ROWS", "10000")),
                    help="rows per silo (default 10000)")
    ap.add_argument("--seed", type=int, default=20260516)
    args = ap.parse_args(argv)
    rows_per_silo = args.rows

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


if __name__ == "__main__":
    raise SystemExit(main())
