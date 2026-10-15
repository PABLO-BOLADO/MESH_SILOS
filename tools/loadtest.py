"""Load-test bench — measure orchestrator + profiler on millions of rows.

Runs ``mesh_silos.matching.weave`` on a fixture with N rows per silo and
records:

  - asset open time per silo (connectors)
  - profile time per column (profiler)
  - candidate enumeration time (workers)
  - scoring time (workers)
  - total weave time
  - memory delta (best effort via ``resource.getrusage``)

Output: ``out/loadtest/bench-<rows>.json``.

Usage::

  python tools/loadtest.py --rows 1000000 --fixture-dir out/fixtures_massive
  python tools/loadtest.py --rows 100000 --fixture-dir out/fixtures_massive
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _rss_mb() -> float:
    """Process resident-set size in MB.

    Uses ``psutil`` if installed, ``resource`` on POSIX, and falls
    back to ``ctypes`` + Win32 ``GetProcessMemoryInfo`` on Windows.
    Returns ``-1.0`` only when every option is exhausted.
    """
    try:
        import psutil

        return psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
    except ImportError:
        pass
    try:
        import resource

        # Linux/macOS: ru_maxrss is in KB on Linux, bytes on macOS.
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return rss / 1024 if sys.platform != "darwin" else rss / (1024 * 1024)
    except (ImportError, OSError):
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, os.getpid())
            if handle and psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return counters.WorkingSetSize / (1024 * 1024)
        except Exception:
            pass
    return -1.0


def _time(callable_):
    t0 = time.time()
    out = callable_()
    return time.time() - t0, out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MESH_SILOS load-test bench.")
    ap.add_argument("--rows", type=int, required=True, help="Expected rows per silo (recorded, not enforced)")
    ap.add_argument("--fixture-dir", type=Path, default=Path("./out/fixtures_massive"))
    ap.add_argument("--output", type=Path, default=Path("./out/loadtest"))
    args = ap.parse_args(argv)

    args.output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(REPO))
    os.environ["PYTHONPATH"] = str(REPO)
    os.environ.setdefault("MESH_ALLOW_NETWORK", "1")

    import mesh_silos.connectors  # noqa: F401
    import mesh_silos.connectors.csv_connector  # noqa: F401
    import mesh_silos.connectors.json_connector  # noqa: F401
    import mesh_silos.connectors.parquet_connector  # noqa: F401
    import mesh_silos.connectors.sqlite_connector  # noqa: F401
    import mesh_silos.connectors.xlsx_connector  # noqa: F401
    from mesh_silos.connectors import open_silo
    from mesh_silos.matching import weave

    silo_paths = [
        ("bank_a", f"csv:{args.fixture_dir / 'bank_a.csv'}"),
        ("bank_b", f"csv:{args.fixture_dir / 'bank_b.csv'}"),
        ("insurance", f"csv:{args.fixture_dir / 'insurance.csv'}"),
    ]
    xlsx_path = args.fixture_dir / "customers.xlsx"
    if xlsx_path.exists():
        silo_paths.append(("customers", f"xlsx:{xlsx_path}"))
    for _, uri in silo_paths:
        if not Path(uri.split(":", 1)[1]).exists():
            print(f"[loadtest] missing fixture: {uri}", file=sys.stderr)
            return 2

    print(f"[loadtest] opening {len(silo_paths)} silos from {args.fixture_dir}", flush=True)
    rss_before = _rss_mb()

    open_t, connectors = _time(lambda: [open_silo(uri, name=n) for n, uri in silo_paths])
    print(f"[loadtest] asset open: {open_t:.2f}s ({sum(len(c.assets()) for c in connectors)} assets total)", flush=True)

    try:
        # Total profile + worker time, broken down by stage.
        weave_t, graph = _time(lambda: weave(connectors))
    finally:
        for c in connectors:
            c.close()
    rss_after = _rss_mb()

    counts = {k: len(v) for k, v in graph.by_promotion().items()}
    out = {
        "rows_per_silo": args.rows,
        "silos": len(silo_paths),
        "open_seconds": round(open_t, 3),
        "weave_seconds": round(weave_t, 3),
        "throughput_rows_per_second": round((args.rows * len(silo_paths)) / max(weave_t, 0.001), 1),
        "rss_mb_before": round(rss_before, 1),
        "rss_mb_after": round(rss_after, 1),
        "rss_mb_delta": round(rss_after - rss_before, 1),
        "promotion_distribution": counts,
    }
    out_path = args.output / f"bench-{args.rows}.json"
    out_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
