"""Measure what the incremental profile cache actually saves.

``docs/PERFORMANCE.md`` used to say the cache "measured slower than profiling
directly", which is why it shipped off. That was true, and the reason was that
the fingerprint of every source file was recomputed **twice per column** — once
for the lookup and once for the store — so a 300-table silo with 8 columns each
read and hashed the same 300 files 4 800 times.

This script measures the fix on the same fixture the other budgets use: build a
warehouse, weave it cold, weave it warm, and print both wall times together with
the cache's own counters. It also asserts the one property that matters
operationally — a warm weave must not re-read a column — because a "faster"
number nobody checks is how the cache came to be wrong in the first place.

Run:  python tools/_measure_incremental.py [--tables 300] [--columns 8]

Exits non-zero if the second weave re-profiled anything, or if it was slower
than the first (allowance for noise: ``--tolerance 0.1``, i.e. 10%).
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from mesh_silos.connectors import open_silo  # noqa: E402
from mesh_silos.fixtures.warehouse import build_warehouse  # noqa: E402
from mesh_silos.matching import OrchestratorConfig, weave  # noqa: E402
from tools._measure_weave_budget import build as build_wide  # noqa: E402


def _freeze(root: Path) -> None:
    """Put a key in place so the payloads are encrypted, and quiet the log."""
    keys = root / "keys"
    keys.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MESH_KEYS_DIR", str(keys))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tables",
        type=int,
        default=300,
        help="Tables per silo, on the enumeration fixture (the ``warehouse`` one).",
    )
    parser.add_argument(
        "--rows",
        type=int,
        default=0,
        help=(
            "Rows per column, on the profile-heavy fixture. ``--rows 0`` means "
            "the enumeration fixture, where profiling is cheap and the cache can "
            "barely win; a non-zero value exercises the regime the cache exists "
            "for, because the cost it saves is proportional to rows read."
        ),
    )
    parser.add_argument(
        "--tolerance",
        type=float,
        default=0.10,
        help="Fraction slower a warm weave may be before this fails (default 0.10).",
    )
    args = parser.parse_args(argv)

    root = Path(tempfile.mkdtemp(prefix="mesh_silos-incremental-"))
    cache_path = root / "cache.sqlite"
    _freeze(root)
    try:
        if args.rows:
            wide = root / "wide"
            built = build_wide(wide, rows=args.rows)
            names = list(built["files"])
            silos = [(Path(n).stem, wide / n) for n in names]
            missing = [str(p) for _n, p in silos if not p.exists()]
            if missing:  # pragma: no cover - defensive
                raise SystemExit(f"fixture reported files that do not exist: {missing}")
        else:
            built = build_warehouse.build(root / "warehouse", tables_per_silo=args.tables)
            silos = [(p.stem, p) for p in built]
        def run(label: str, cache: Path | None) -> tuple[float, dict]:
            stats: dict = {}
            conns = [open_silo(str(path), name=name) for name, path in silos]
            try:
                start = time.perf_counter()
                weave(
                    conns,
                    config=OrchestratorConfig(cache_path=cache, threads=4),
                    cache_stats=stats,
                )
                elapsed = time.perf_counter() - start
            finally:
                for c in conns:
                    c.close()
            print(f"[{label}] {elapsed:.3f} s  {stats}")
            return elapsed, stats

        # Three runs, because two of them answer different questions. The
        # baseline retires the claim this whole feature was switched off for
        # ("it measured slower than profiling directly"); cold vs warm measures
        # the saving the operator actually gets.
        baseline, _ = run("baseline (no cache)", None)
        cold, cold_stats = run("cold cache", cache_path)
        warm, warm_stats = run("warm cache", cache_path)

        problems: list[str] = []
        if not cold_stats.get("enabled"):
            problems.append("the cache was not enabled at all")
        if warm_stats.get("profiles_reused") != warm_stats.get("columns"):
            problems.append(
                f"warm weave reused {warm_stats.get('profiles_reused')} of "
                f"{warm_stats.get('columns')} profiles: something re-profiled"
            )
        # One read per **file** per run, whatever the column count — not zero.
        # A file is stat'ed per column (cheap) and hashed once, so that a silo
        # whose file changed underneath is noticed on the next run.
        if warm_stats.get("files_hashed") != len(silos):
            problems.append(
                f"warm weave hashed {warm_stats.get('files_hashed')} file(s) for "
                f"{len(silos)} source file(s): the memo should hash each exactly once"
            )
        if cold_stats.get("encryption") != "aes-256-gcm":
            problems.append(
                f"payloads were not encrypted ({cold_stats.get('encryption')!r})"
            )
        if warm > baseline:
            problems.append(
                f"the cached weave was slower than not caching: {warm:.3f} s vs "
                f"baseline {baseline:.3f} s — the objection that kept this off"
            )
        if warm > cold * (1 + args.tolerance):
            problems.append(
                f"the warm weave was slower than the cold one: {warm:.3f} s vs {cold:.3f} s"
            )

        print(f"cache file: {cache_path} ({cache_path.stat().st_size} bytes)")
        if problems:
            print("\nFAIL:")
            for p in problems:
                print(f"  - {p}")
            return 1
        print(
            f"\nPASS: {args.tables} tables/silo; baseline {baseline:.3f} s -> "
            f"cold {cold:.3f} s -> warm {warm:.3f} s "
            f"({baseline / warm:.1f}x faster than no cache); "
            f"{len(silos)} file(s) hashed once each, 0 column(s) re-read, "
            f"payloads encrypted."
        )
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
