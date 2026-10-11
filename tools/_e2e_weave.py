"""End-to-end weave probe — runs the orchestrator for real against a
fixture directory and reports what it actually matched.

This is the honest version of the bench: it opens every silo via the
real connector stack, lets every worker run, builds the EvidenceGraph,
and prints the promotion distribution + a sample of matched pairs.
Use this to verify the program genuinely matches things, not just
that connectors can read files.

Usage::
  python tools/_e2e_weave.py --root out/synthetic_bank --name synthetic_bank
  python tools/_e2e_weave.py --root out/public_data     --name public_data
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

# Disable LLM — algorithmic only.
os.environ["SILOS_LLM_DISABLED"] = "1"

import silos_mesh.connectors  # noqa: E402, F401
import silos_mesh.connectors.csv_connector  # noqa: E402, F401
import silos_mesh.connectors.json_connector  # noqa: E402, F401
import silos_mesh.connectors.parquet_connector  # noqa: E402, F401
import silos_mesh.connectors.sqlite_connector  # noqa: E402, F401
import silos_mesh.connectors.xlsx_connector  # noqa: E402, F401
from silos_mesh.connectors import open_silo  # noqa: E402
from silos_mesh.matching import weave  # noqa: E402


def _discover_silos(root: Path) -> list[tuple[str, str]]:
    """Find every silo file under ``root`` and build (name, uri) pairs.

    Naming convention: the file stem becomes the silo name. Files in
    sub-directories are tagged with the parent directory so the user
    can group related silos (e.g. public_data/hospitales.xlsx).
    """
    silos: list[tuple[str, str]] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if p.suffix.lower() in {".csv", ".json", ".sqlite", ".parquet", ".xlsx"}:
            scheme = {".csv": "csv", ".json": "json", ".sqlite": "sqlite", ".parquet": "parquet", ".xlsx": "xlsx"}[
                p.suffix.lower()
            ]
            # Use relative path under root for the silo name to keep
            # the weave report compact when fixtures have subdirs.
            rel = p.relative_to(root)
            name = str(rel.with_suffix("")).replace("\\", "/")
            silos.append((name, f"{scheme}:{p.resolve()}"))
    return silos


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--name", required=True, help="Human-readable label written into the report")
    ap.add_argument("--out", type=Path, default=Path("./out/e2e-weave.json"))
    args = ap.parse_args()

    args.root = args.root.resolve()
    if not args.root.exists():
        print(f"[e2e] missing root: {args.root}", file=sys.stderr)
        return 2

    silos = _discover_silos(args.root)
    if not silos:
        print(f"[e2e] no silos found under {args.root}", file=sys.stderr)
        return 3

    print(f"[e2e] opening {len(silos)} silos under {args.root}")
    for name, uri in silos:
        print(f"  {name:40s}  {uri}")

    connectors = []
    open_t0 = time.time()
    for name, uri in silos:
        try:
            c = open_silo(uri, name=name)
            connectors.append(c)
        except Exception as e:
            print(f"[e2e] open failed: {uri}: {type(e).__name__}: {e}", file=sys.stderr)
    print(f"[e2e] asset open: {time.time() - open_t0:.2f}s")

    weave_t0 = time.time()
    try:
        graph = weave(connectors)
    finally:
        for c in connectors:
            try:
                c.close()
            except Exception:
                pass
    weave_dt = time.time() - weave_t0

    by_promo = graph.by_promotion()
    counts = {k: len(v) for k, v in by_promo.items()}
    total_pairs = sum(counts.values())

    # Sample of actual matches.
    sample = []
    for promo in ("MATCH", "CANDIDATE_LIKELY", "NO"):
        for p in by_promo.get(promo, [])[:5]:
            sample.append(
                {
                    "promotion": promo,
                    "left": f"{p.left.silo}.{p.left.asset}.{p.left.column}",
                    "right": f"{p.right.silo}.{p.right.asset}.{p.right.column}",
                    "best_score": p.best_score,
                    "n_evidences": len(p.evidence),
                    "evidence_types": sorted({e.evidence_type.value for e in p.evidence}),
                }
            )

    report = {
        "label": args.name,
        "root": str(args.root),
        "n_silos": len(connectors),
        "asset_open_seconds": round(time.time() - open_t0, 3),
        "weave_seconds": round(weave_dt, 3),
        "pairs_total": total_pairs,
        "promotion_distribution": counts,
        "sample_pairs": sample,
    }

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print()
    print(f"[e2e] weave: {weave_dt:.2f}s  total pairs: {total_pairs}")
    print("[e2e] promotion distribution:")
    for k in sorted(counts):
        a = counts[k]
        pct = round(100 * a / max(total_pairs, 1), 2)
        print(f"  {k:18s}  {a:6d}  ({pct}%)")
    print("[e2e] sample of actual matches:")
    for s in sample[:10]:
        print(
            f"  [{s['promotion']:16s}] {s['left']:40s} <-> {s['right']:40s}"
            f"  score={s['best_score']:.2f}  types={s['evidence_types']}"
        )
    print(f"\n[e2e] full report: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
