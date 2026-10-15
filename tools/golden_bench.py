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

from golden_set import (  # noqa: E402
    derive_truth_from_evidence,
    score,
    truth_from_ground_truth,
    weave_column_keys,
)

import mesh_silos.connectors  # noqa: E402, F401
import mesh_silos.connectors.csv_connector  # noqa: E402, F401
import mesh_silos.connectors.json_connector  # noqa: E402, F401
import mesh_silos.connectors.parquet_connector  # noqa: E402, F401
import mesh_silos.connectors.sqlite_connector  # noqa: E402, F401
import mesh_silos.connectors.xlsx_connector  # noqa: E402, F401
from mesh_silos.connectors import open_silo  # noqa: E402
from mesh_silos.fixtures.ground_truth import GroundTruth  # noqa: E402
from mesh_silos.fixtures.ground_truth import resolve as resolve_truth  # noqa: E402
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


def declared_truth_for(name: str) -> GroundTruth | None:
    """The declared truth for a fixture, if one ships with the repo.

    Imported lazily because ``build_fixture`` refuses to load without pyarrow
    (it raises ``SystemExit`` with the install hint), and a benchmark that dies
    on import is worse than one that falls back to the derived, circular path
    with a warning.
    """
    if name != "synthetic_bank":
        return None
    try:
        from mesh_silos.fixtures.synthetic_bank.build_fixture import GROUND_TRUTH
    except SystemExit as exc:  # pragma: no cover - depends on the environment
        print(f"[golden] declared truth unavailable: {exc}", file=sys.stderr)
        return None
    return GROUND_TRUTH


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--out-dir", type=Path, default=Path("./out/golden"))
    ap.add_argument(
        "--truth",
        default="auto",
        help=(
            "'auto' uses a declared truth when one ships for --name and the "
            "derived one otherwise; 'derived' forces the circular path; "
            "'none' refuses to score without a declaration; anything else is "
            "read as a path to a ground-truth JSON manifest."
        ),
    )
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

    truth: GroundTruth | None
    if args.truth == "derived":
        truth = None
    elif args.truth == "auto":
        truth = declared_truth_for(args.name)
    elif args.truth == "none":
        print(
            f"[golden] --truth none and no declared truth for {args.name!r}: "
            f"nothing to score against.",
            file=sys.stderr,
        )
        return 4
    else:
        from mesh_silos.fixtures.ground_truth import load_ground_truth

        truth = load_ground_truth(args.truth)

    truth_diagnostics: dict = {}
    if truth is None:
        golden = derive_truth_from_evidence(pairs)
        truth_source = "derived (circular: reads the matcher's own VALUE_OVERLAP)"
    else:
        truth_diagnostics = resolve_truth(weave_column_keys(pairs), truth)
        if truth_diagnostics["columns_declared"] == 0:
            print(
                f"[golden] the {truth.fixture!r} declaration matched none of the "
                f"{truth_diagnostics['columns_seen']} columns in this weave "
                f"({truth_diagnostics['columns_undeclared']} undeclared). "
                f"Scoring would compute a number over an empty reference, so "
                f"this run stops here. Check the silo names and the asset names: "
                f"SQLite reports the table, the flat-file connectors report the "
                f"file name.",
                file=sys.stderr,
            )
            return 5
        golden = truth_from_ground_truth(pairs, truth)
        truth_source = f"declared ({truth.fixture})"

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
            "truth_source": truth_source,
            "truth_diagnostics": truth_diagnostics,
        }
    )

    score_path = args.out_dir / f"{args.name}.score.json"
    score_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print()
    print(f"[golden] {args.name}: weave {weave_s:.2f}s, {len(pairs)} pairs")
    print(f"[golden] truth: {truth_source}")
    if truth_diagnostics:
        print(
            f"[golden] truth matched {truth_diagnostics['declared_matched']} of "
            f"{truth_diagnostics['declared_total']} declared columns; "
            f"{truth_diagnostics['columns_undeclared']} weave columns undeclared"
        )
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
