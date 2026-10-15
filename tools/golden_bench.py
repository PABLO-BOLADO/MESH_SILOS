"""Produce a weave.json and score it against the derived golden set.

Wraps the real orchestrator + the real JSON exporter, then runs the
precision/recall scorer. This is the honest accuracy report MESH_SILOS was
missing: not just "how many pairs in each bucket" but "of the pairs we
promoted, how many were right".

Usage::

    python tools/golden_bench.py --root out/public_data --name public_data
    python tools/golden_bench.py --root out/synthetic_bank --name synthetic_bank

Output: ``out/golden/<name>.weave.json`` and ``out/golden/<name>.score.json``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

# Algorithmic only — the LLM is optional and may be unavailable.
os.environ.setdefault("MESH_LLM_DISABLED", "1")

from golden_set import derive_truth_from_evidence, score  # noqa: E402

import mesh_silos.connectors  # noqa: E402, F401
import mesh_silos.connectors.csv_connector  # noqa: E402, F401
import mesh_silos.connectors.json_connector  # noqa: E402, F401
import mesh_silos.connectors.parquet_connector  # noqa: E402, F401
import mesh_silos.connectors.sqlite_connector  # noqa: E402, F401
import mesh_silos.connectors.xlsx_connector  # noqa: E402, F401
from mesh_silos.connectors import open_silo  # noqa: E402
from mesh_silos.matching import weave  # noqa: E402
from mesh_silos.outputs.json_export import write_candidates_json  # noqa: E402

_SUFFIX_SCHEME = {
    ".csv": "csv",
    ".json": "json",
    ".sqlite": "sqlite",
    ".parquet": "parquet",
    ".xlsx": "xlsx",
}


def discover(root: Path) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in _SUFFIX_SCHEME:
            rel = p.relative_to(root)
            name = str(rel.with_suffix("")).replace("\\", "/")
            out.append((name, f"{_SUFFIX_SCHEME[p.suffix.lower()]}:{p.resolve()}"))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--out-dir", type=Path, default=Path("./out/golden"))
    args = ap.parse_args(argv)

    root = args.root.resolve()
    if not root.exists():
        print(f"[golden] missing root: {root}", file=sys.stderr)
        return 2

    silos = discover(root)
    if not silos:
        print(f"[golden] no silos under {root}", file=sys.stderr)
        return 3

    print(f"[golden] opening {len(silos)} silos from {root}")
    connectors = []
    for name, uri in silos:
        try:
            connectors.append(open_silo(uri, name=name))
        except Exception as e:
            print(f"[golden] open failed {uri}: {type(e).__name__}: {e}", file=sys.stderr)

    t0 = time.time()
    try:
        graph = weave(connectors)
    finally:
        for c in connectors:
            try:
                c.close()
            except Exception:
                pass
    weave_s = time.time() - t0

    args.out_dir.mkdir(parents=True, exist_ok=True)
    weave_path = args.out_dir / f"{args.name}.weave.json"
    write_candidates_json(graph, weave_path)

    data = json.loads(weave_path.read_text(encoding="utf-8"))
    pairs = [p for plist in data.get("by_promotion", {}).values() for p in plist]

    golden = derive_truth_from_evidence(pairs)
    result = score(pairs, golden)
    result.update(
        {
            "fixture": args.name,
            "root": str(root),
            "weave_seconds": round(weave_s, 3),
            "pairs_total": len(pairs),
            "promotion_distribution": {k: len(v) for k, v in data.get("by_promotion", {}).items()},
            "golden_matches": sum(1 for g in golden if g.label == "match"),
            "golden_non_matches": sum(1 for g in golden if g.label == "non_match"),
        }
    )

    score_path = args.out_dir / f"{args.name}.score.json"
    score_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print()
    print(f"[golden] {args.name}: weave {weave_s:.2f}s, {len(pairs)} pairs")
    print(
        f"[golden] labelled {result['labelled_pairs']} pairs "
        f"({result['golden_matches']} match / "
        f"{result['golden_non_matches']} non-match)"
    )
    print(f"[golden] confusion: {result['confusion']}")
    print(f"[golden] precision={result['match_precision']} recall={result['match_recall']} f1={result['match_f1']}")
    print(f"[golden] wrote {score_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
