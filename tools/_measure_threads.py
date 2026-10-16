"""Measure the weave against the pool size, on both workload axes.

Both orchestrator pools used to be a literal ``4``, regardless of the host: four
on a 16-core machine and four on a two-core laptop. `OrchestratorConfig.threads`
replaced it, and this tool is what justifies a default rather than assuming one.

It is also the measurement that decides Phase 2 item 7 of
``docs/IMPROVEMENT_PLAN.md`` — "read-concurrency in the connector" (§2.2). The
plan's hypothesis was that the four profiling threads serialise behind
`SQLiteConnector._lock`, so making reads concurrent should give "up to 4x". That
hypothesis is only worth the risk of a concurrent-read refactor of a
read-only-enforcement path if the curve is still *rising* with the lock as the
only remaining explanation. If the curve is flat or falling, the lock is not the
bottleneck and the refactor would buy nothing.

Two axes, because they are bounded by different things:

* ``--tables`` — thousands of small tables. Almost all the cost is
  ``signature_from_values``, which is pure Python and holds the GIL.
* ``--rows`` — a few wide files. More of the cost is parsing, which releases the
  GIL and can therefore overlap.

Measured 2026-10-16 on the reference machine (16 CPUs available), LLM disabled.
See docs/PERFORMANCE.md for the reading; both axes get *slower* with more
threads, which is why the default is small and Phase 2 item 7 was not done.

Run:  python tools/_measure_threads.py --tables 300 --threads 1,2,4,8,16
      python tools/_measure_threads.py --rows 50000 --threads 1,2,4,8
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

os.environ.setdefault("MESH_LLM_DISABLED", "1")

from mesh_silos.connectors import open_silo  # noqa: E402
from mesh_silos.matching import OrchestratorConfig, weave  # noqa: E402


def _one_run(uris: list[tuple[str, str]], threads: int) -> tuple[float, int]:
    conns = [open_silo(u, name=n) for n, u in uris]
    try:
        t0 = time.perf_counter()
        graph = weave(conns, config=OrchestratorConfig(threads=threads))
        wall = time.perf_counter() - t0
        pairs = sum(1 for _ in graph.all_pairs())
    finally:
        for c in conns:
            c.close()
    return wall, pairs


def _warehouse(root: Path, tables: int, seed: int) -> list[tuple[str, str]]:
    from mesh_silos.fixtures.warehouse import build

    build(root, tables_per_silo=tables, seed=seed)
    return [(p.stem, f"sqlite:{p}") for p in sorted(root.glob("*.db"))]


def _massive(root: Path, rows: int, seed: int) -> list[tuple[str, str]]:
    from mesh_silos.fixtures.massive.build_massive import build

    build(root, rows=rows, seed=seed)
    uris = [(p.stem, f"csv:{p.resolve()}") for p in sorted(root.glob("*.csv"))]
    uris += [(p.stem, f"xlsx:{p.resolve()}") for p in sorted(root.glob("*.xlsx"))]
    return uris


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tables", type=int, default=0, help="tables per silo (warehouse axis)")
    ap.add_argument("--rows", type=int, default=0, help="rows per silo (wide-file axis)")
    ap.add_argument("--threads", default="1,2,4,8,16",
                    help="comma-separated pool sizes to measure")
    ap.add_argument("--seed", type=int, default=20261015)
    args = ap.parse_args(argv)

    if not args.tables and not args.rows:
        args.tables = 300
    sizes = [int(s) for s in args.threads.split(",") if s.strip()]

    with tempfile.TemporaryDirectory(prefix="mesh_silos-threads-") as td:
        root = Path(td)
        if args.tables:
            uris = _warehouse(root, args.tables, args.seed)
            label = f"warehouse: {len(uris)} silos, {args.tables} tables each"
        else:
            uris = _massive(root, args.rows, args.seed)
            label = f"wide files: {len(uris)} silos, {args.rows:,} rows each"

        print(f"[threads] {label}")
        print()
        print(f"  {'threads':>8} {'wall s':>9} {'pairs':>7} {'vs 1 thread':>12}")
        base = None
        results: list[tuple[int, float, int, float]] = []
        for n in sizes:
            wall, pairs = _one_run(uris, n)
            if base is None:
                base = wall
            speedup = base / wall if wall else float("inf")
            results.append((n, wall, pairs, speedup))
            print(f"  {n:>8} {wall:>9.3f} {pairs:>7} {speedup:>11.2f}x")

    print()
    cpus = getattr(os, "process_cpu_count", None)
    count = (cpus() if callable(cpus) else None) or os.cpu_count() or 1
    best = min(results, key=lambda r: r[1])
    print(f"[threads] host allows {count} CPU(s); best measured: "
          f"{best[0]} thread(s) at {best[1]:.3f} s")
    print("[threads] read the curve, not the minimum: a flat tail means the "
          "pool size is no longer the constraint")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
