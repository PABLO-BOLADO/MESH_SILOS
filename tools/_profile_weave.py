"""Where does the weave actually spend its time?

The product claims 500k rows/s. That is the throughput number, not the
breakdown. Before optimising anything further it is worth knowing which
stage dominates, because the answer decides where effort is worth
spending.
"""
from __future__ import annotations

import cProfile
import io
import os
import pstats
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

os.environ.setdefault("SILOS_LLM_DISABLED", "1")

import silos_mesh.connectors  # noqa: E402,F401
from silos_mesh.connectors import open_silo  # noqa: E402
from silos_mesh.matching import weave  # noqa: E402


def main() -> int:
    root = REPO / "out" / "fixtures_1M"
    if not root.exists():
        print(f"missing {root}; build it with")
        print("  python tests/fixtures/massive/build_massive.py "
              "--rows 1000000 --out-dir out/fixtures_1M")
        return 2

    uris = []
    for p in sorted(root.glob("*.csv")):
        uris.append((p.stem, f"csv:{p.resolve()}"))
    connectors = [open_silo(u, name=n) for n, u in uris]

    t0 = time.perf_counter()
    prof = cProfile.Profile()
    prof.enable()
    graph = weave(connectors)
    prof.disable()
    wall = time.perf_counter() - t0

    for c in connectors:
        c.close()

    n_pairs = sum(1 for _ in graph.all_pairs())
    print(f"rows/silo   : {sum(1 for _ in uris)} files")
    print(f"wall        : {wall:.2f} s")
    print(f"pairs       : {n_pairs}")
    print(f"pairs/s     : {n_pairs / wall:.0f}")

    print("\n--- hottest functions ---")
    s = io.StringIO()
    ps = pstats.Stats(prof, stream=s).sort_stats("cumulative")
    ps.print_stats(18)
    for line in s.getvalue().splitlines():
        if "function calls" in line or "ncalls" in line:
            continue
        print("  " + line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())