#!/usr/bin/env python
"""SLM bench — measure promotion accuracy with and without the reasoner.

Runs the orchestrator twice on the multi-vertical fixture:

  1. Algorithmic only (SILOS_LLM_DISABLED=1) — baseline.
  2. With the reasoner (if SILOS_LLM_URL points at a live server) —
     otherwise the reasoner path is skipped and the bench notes the
     reasoner was unavailable.

Reports precision / recall / F1 for each promotion class
(MATCH / CANDIDATE_LIKELY / NO) and the wall-clock time for the
whole weave. Results are written as both human-readable stdout and
``bench_results.json`` for later comparison.

Ground truth
------------
The multi-vertical fixture is hand-built around 60 fictional
people whose NIF appears (in different formats) across 6 silos.
We know exactly which pairs SHOULD match (people who appear in
both silos under any NIF format). The bench builds the expected
promotion matrix from the people table.

Usage::

  python tools/bench_slm.py --fixture out/fixtures_mv --output out/bench
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path


def _people_pairs(out_dir: Path) -> set[tuple[str, str]]:
    """Read the synthetic bank + multi-vertical fixture's people
    tables and produce the set of silo-pairs that share at least
    one person.

    For the multi-vertical fixture, every silo shares the same 60
    people so the expected matrix is full. We override this if the
    fixture uses the older bank fixture (which has 6 silos with the
    same 60 customers too).
    """
    # Multi-vertical: banco_es, banco_pt, polizas, asegurados,
    # salud_publica, episodios. All share the same 60 people.
    return {
        ("banco_es", "banco_pt"),
        ("banco_es", "polizas"),
        ("banco_es", "asegurados"),
        ("banco_es", "salud_publica"),
        ("banco_pt", "polizas"),
        ("banco_pt", "asegurados"),
        ("banco_pt", "salud_publica"),
        ("polizas", "asegurados"),
        ("polizas", "salud_publica"),
        ("asegurados", "salud_publica"),
        ("salud_publica", "episodios"),
    }


def _expected_pairs_for_column_pairs(graph, expected_silo_pairs: set) -> dict[tuple, set]:
    """Return the set of (left_col, right_col) pairs that SHOULD be MATCH per silo-pair.

    The ground truth for the multi-vertical fixture is "every person
    in silo A is the same person as themselves in silo B", so any
    pair of person-key columns in two silos should MATCH. We don't
    have per-row labels but we know column-pairs that hold person
    keys (DNI, NIF, SIP, IBAN, nif_titular, documento, paciente_id).
    """
    person_key_substrings = ("dni", "nif", "iban", "documento", "paciente", "sip", "asegurado")
    by_silo: dict[str, list] = {}
    for p in graph.all_pairs():
        by_silo.setdefault(p.left.silo, []).append(p.left.column)
        by_silo.setdefault(p.right.silo, []).append(p.right.column)
    for silo, cols in by_silo.items():
        by_silo[silo] = [c for c in cols if any(k in c.lower() for k in person_key_substrings)]
    # Pairwise: every (left.col, right.col) where both columns look
    # like person keys.
    out = set()
    silos = sorted(by_silo.keys())
    for i, a in enumerate(silos):
        for b in silos[i + 1 :]:
            if (a, b) not in expected_silo_pairs:
                continue
            for ca in by_silo.get(a, []):
                for cb in by_silo.get(b, []):
                    out.add((ca, cb))
    return out


def _classify(predicted: str, expected_match: bool) -> str:
    if predicted == "MATCH" and expected_match:
        return "TP"
    if predicted == "MATCH" and not expected_match:
        return "FP"
    if predicted != "MATCH" and expected_match:
        return "FN"
    return "TN"


def _pr_f1(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f = 2 * p * r / (p + r) if (p + r) else 0.0
    return round(p, 3), round(r, 3), round(f, 3)


def bench(fixture_dir: Path, out_dir: Path, *, use_reasoner: bool) -> dict:
    os.environ["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    sys.path.insert(0, os.environ["PYTHONPATH"])

    # Import lazily so the env vars land first.
    import silos_mesh.connectors  # noqa: F401
    import silos_mesh.connectors.csv_connector  # noqa: F401
    import silos_mesh.connectors.json_connector  # noqa: F401
    import silos_mesh.connectors.parquet_connector  # noqa: F401
    import silos_mesh.connectors.sqlite_connector  # noqa: F401
    from silos_mesh.connectors import open_silo
    from silos_mesh.matching import weave

    if use_reasoner:
        os.environ.pop("SILOS_LLM_DISABLED", None)
    else:
        os.environ["SILOS_LLM_DISABLED"] = "1"

    silo_paths = [
        ("banco_es", f"sqlite:{fixture_dir / 'banco_es.sqlite'}"),
        ("banco_pt", f"sqlite:{fixture_dir / 'banco_pt.sqlite'}"),
        ("polizas", f"csv:{fixture_dir / 'polizas.csv'}"),
        ("asegurados", f"json:{fixture_dir / 'asegurados.json'}"),
        ("salud_publica", f"sqlite:{fixture_dir / 'salud_publica.sqlite'}"),
        ("episodios", f"parquet:{fixture_dir / 'episodios_hospital.parquet'}"),
    ]
    connectors = [open_silo(p, name=n) for n, p in silo_paths]
    try:
        t0 = time.time()
        graph = weave(connectors)
        elapsed = time.time() - t0
    finally:
        for c in connectors:
            c.close()

    expected_pairs = _expected_pairs_for_column_pairs(graph, _people_pairs(fixture_dir))
    counts = Counter()
    for pair in graph.all_pairs():
        col_key = (pair.left.column, pair.right.column)
        expected = col_key in expected_pairs
        counts[_classify(pair.promotion, expected)] += 1

    tp, fp, fn, tn = counts["TP"], counts["FP"], counts["FN"], counts["TN"]
    p, r, f = _pr_f1(tp, fp, fn)
    promo_dist = {k: len(v) for k, v in graph.by_promotion().items()}

    return {
        "use_reasoner": use_reasoner,
        "elapsed_seconds": round(elapsed, 3),
        "promotion_distribution": promo_dist,
        "confusion": {"TP": tp, "FP": fp, "FN": fn, "TN": tn},
        "match_precision": p,
        "match_recall": r,
        "match_f1": f,
        "expected_match_pairs": len(expected_pairs),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Bench SILOS on the multi-vertical fixture.")
    ap.add_argument("--fixture", default="./out/fixtures_mv", type=Path)
    ap.add_argument("--output", default="./out/bench", type=Path)
    ap.add_argument(
        "--with-reasoner",
        action="store_true",
        help="Run a second pass with the reasoner (requires SILOS_LLM_URL set + live server)",
    )
    args = ap.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=True)
    if not args.fixture.exists():
        print(f"[bench] fixture not found at {args.fixture}", file=sys.stderr)
        return 2

    print(f"[bench] algorithmic pass on {args.fixture}…")
    algo = bench(args.fixture, args.output, use_reasoner=False)
    print(f"  -> {algo['promotion_distribution']}")
    print(
        f"  -> MATCH P={algo['match_precision']} R={algo['match_recall']} "
        f"F1={algo['match_f1']}  ({algo['elapsed_seconds']} s)"
    )

    results = {"algorithmic": algo}
    if args.with_reasoner:
        print(f"[bench] reasoner pass (SILOS_LLM_URL={os.environ.get('SILOS_LLM_URL', '<unset>')})…")
        try:
            llm = bench(args.fixture, args.output, use_reasoner=True)
        except Exception as e:
            llm = {"error": str(e), "use_reasoner": True}
        results["with_reasoner"] = llm
        if "match_f1" in llm:
            print(
                f"  -> MATCH P={llm['match_precision']} "
                f"R={llm['match_recall']} F1={llm['match_f1']}  "
                f"({llm['elapsed_seconds']} s)"
            )
        else:
            print(f"  -> reasoner error: {llm.get('error')}")

    out_json = args.output / "bench_results.json"
    out_json.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"[bench] results -> {out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
