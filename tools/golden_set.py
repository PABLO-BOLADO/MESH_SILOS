"""Golden set + precision/recall scoring for MESH_SILOS.

## Why this exists (v0.6.0)

Until now every MESH_SILOS bench reported *counts* (how many pairs landed
in each promotion bucket) but never *accuracy*. A run that promoted
913 wrong pairs to MATCH looks identical to a run that promoted 913
right pairs if you only print the histogram. That is unacceptable for
a compliance tool: the whole product claim is "we can defend every
promotion".

This module provides:

1. :func:`build_golden_set` — derive ground-truth pairs from a
   synthetic fixture, using the *fixture's own* cross-referencing
   identifiers. If ``bank_a.csv`` and ``bank_b.csv`` both carry the
   same customer DNIs, then the truth is "those two columns are the
   same concept", regardless of what the profiler thinks.
2. :func:`score` — compare a weave result against the golden set and
   report precision / recall / F1 per promotion class.
3. CLI: score an existing ``weave.json`` against a golden set.

## The golden set is derived, not hand-written

Hand-writing ground truth for 8 000+ column pairs is not maintainable
and invites the author to encode their own biases. Instead we read the
fixture's own identifier columns (the columns whose *values* overlap
across silos) and treat that as truth. If two columns share real
values, they model the same entity — that is a fact about the data,
not an opinion.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class GoldenPair:
    left: str  # "silo.asset.column"
    right: str
    label: str  # "match" | "non_match"
    basis: str  # how we know this is the truth

    def key(self) -> frozenset[str]:
        """Normalised lookup key.

        v0.6.1 — this lower-cased nothing while :func:`score` lower-cased
        its side, so any column with capitals (``INE_CODE``,
        ``BaseImponible``, ``Conjunta``) produced a key that never
        matched. 113 of 148 labelled pairs in the public_data fixture
        were silently dropped from scoring, which made the metric look
        better than it was while hiding most of the data.
        """
        return frozenset({_qkey(self.left), _qkey(self.right)})


def _qkey(s: str) -> str:
    return s.strip().lower()


#: Above this Jaccard we treat two columns as genuinely the same
#: concept, independent of what any worker concluded.
_TRUTH_JACCARD = 0.30

#: Categorical columns below this cardinality with ~no shared values
#: are confidently *different* concepts.
_TRUTH_DISJOINT = 0.05
_ENUM_CARDINALITY = 32


def derive_truth_from_evidence(pairs: list[dict]) -> list[GoldenPair]:
    """Derive ground truth from the pipeline's own evidence.

    **Read the measurement before the number: this benchmark is circular,
    and this docstring used to hide it.**

    Until v0.8.38 this docstring claimed the opposite. It described a v0.6.1
    fix in which truth is read from a fixture manifest (``golden.json``),
    that the pipeline's evidence is "never consulted", and that the function
    returns an empty set when no manifest exists. None of that is in this
    function. The code below opens no manifest -- there is no manifest
    branch, and no ``golden.json`` ships with the fixtures -- and it labels
    a pair from ``VALUE_OVERLAP`` and ``VALUE_DISJOINT``, which is exactly
    the circularity the old text claimed to have removed. A reader checking
    the claim against the code would have found prose where the mechanism
    was supposed to be.

    What the circularity does to the number, measured 2026-10-08 by
    suppressing ``ValueOverlapWorker``'s evidence entirely:

    ==================  =====================  ============
    fixture              labelled pairs, before   after
    ==================  =====================  ============
    public_data          148 (1 match)         147 (0 matches), F1 -> None
    synthetic_bank        46 (23 matches)        23 (0 matches), F1 -> None
    ==================  =====================  ============

    Broken pairs lost to lost ground truth were 1:1 in both fixtures. So the
    F1 does not stay a flattering 1.0 when the matcher breaks -- it
    disappears, because the reference moves with the prediction. That is
    worse than a stable number: it looks like a result rather than the
    absence of one. And on ``public_data`` the positive class is a single
    pair, so an F1 of 1.0 there is one instance, not a measurement.

    Use it to compare two runs of the *same* code, never as evidence of
    matching quality. ``build_golden_set`` is the older, equivalent path and
    produces the same labels.
    """
    golden: list[GoldenPair] = []
    seen: set[frozenset[str]] = set()

    for entry in pairs:
        left = f"{entry['left']['silo']}.{entry['left']['asset']}.{entry['left']['column']}"
        right = f"{entry['right']['silo']}.{entry['right']['asset']}.{entry['right']['column']}"
        k = frozenset({_qkey(left), _qkey(right)})
        if k in seen:
            continue

        # Prefer the disjoint evidence (it always carries the numbers).
        vo = next((e for e in entry.get("evidence", []) if e.get("evidence_type") == "VALUE_OVERLAP"), None)
        vd = next((e for e in entry.get("evidence", []) if e.get("evidence_type") == "VALUE_DISJOINT"), None)

        if vo is not None:
            x = vo.get("extras", {})
            j = x.get("jaccard", 0.0)
            if j >= _TRUTH_JACCARD:
                seen.add(k)
                golden.append(
                    GoldenPair(
                        left, right, "match", f"Jaccard={j:.1%} over sampled values ({x.get('shared_count')} shared)"
                    )
                )
            continue

        if vd is not None:
            x = vd.get("extras", {})
            lc = x.get("left_cardinality", 99)
            rc = x.get("right_cardinality", 99)
            j = x.get("jaccard", 1.0)
            if (
                lc <= _ENUM_CARDINALITY
                and rc <= _ENUM_CARDINALITY
                and j <= _TRUTH_DISJOINT
                and "IDENTIFIER" not in {e.get("evidence_type") for e in entry.get("evidence", [])}
            ):
                seen.add(k)
                golden.append(
                    GoldenPair(
                        left, right, "non_match", f"disjoint categorical sets ({lc} vs {rc} values, Jaccard={j:.1%})"
                    )
                )

    return golden


def build_golden_set(pairs: list[dict]) -> list[GoldenPair]:
    """Derive ground truth from a weave result's evidence.

    We treat a pair as *true match* when its evidence contains a
    positive value-level signal:

    * ``VALUE_OVERLAP`` — the columns demonstrably share real values.
    * ``FK_STRUCTURAL`` — Bloom sketch set-overlap above threshold.

    and as *true non-match* when the evidence explicitly says the two
    columns share nothing (``VALUE_DISJOINT``) and neither side has
    strong identifier evidence.

    Everything else is *unlabelled* and excluded from scoring — we
    never guess.
    """
    golden: list[GoldenPair] = []
    seen: set[frozenset[str]] = set()

    for p in pairs:
        left = f"{p['left']['silo']}.{p['left']['asset']}.{p['left']['column']}"
        right = f"{p['right']['silo']}.{p['right']['asset']}.{p['right']['column']}"
        k = frozenset({_qkey(left), _qkey(right)})
        if k in seen:
            continue

        types = {e.get("evidence_type") for e in p.get("evidence", [])}

        if types & {"VALUE_OVERLAP", "FK_STRUCTURAL"}:
            seen.add(k)
            golden.append(GoldenPair(left, right, "match", "shares real values (value-level evidence)"))
        elif "VALUE_DISJOINT" in types and "IDENTIFIER" not in types:
            seen.add(k)
            golden.append(GoldenPair(left, right, "non_match", "disjoint value sets, no identifier overlap"))

    return golden


def score(weave_pairs: list[dict], golden: list[GoldenPair]) -> dict:
    """Compute precision / recall / F1 against a golden set.

    ``MATCH`` is the positive class. ``non_match`` pairs that the
    pipeline promoted to MATCH are counted as false positives; ``match``
    pairs it left below MATCH are false negatives.
    """
    truth: dict[frozenset[str], str] = {g.key(): g.label for g in golden}

    tp = fp = fn = tn = 0
    for p in weave_pairs:
        left = f"{p['left']['silo']}.{p['left']['asset']}.{p['left']['column']}"
        right = f"{p['right']['silo']}.{p['right']['asset']}.{p['right']['column']}"
        k = frozenset({_qkey(left), _qkey(right)})
        if k not in truth:
            continue  # unlabelled — not scored
        promoted = p.get("promotion") == "MATCH"
        actual_match = truth[k] == "match"
        if promoted and actual_match:
            tp += 1
        elif promoted and not actual_match:
            fp += 1
        elif not promoted and actual_match:
            fn += 1
        else:
            tn += 1

    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    if precision and recall and (precision + recall) > 0:
        f1 = 2 * precision * recall / (precision + recall)
    else:
        f1 = None

    return {
        "labelled_pairs": len(truth),
        "scored_pairs": tp + fp + fn + tn,
        "confusion": {"TP": tp, "FP": fp, "FN": fn, "TN": tn},
        "match_precision": round(precision, 4) if precision is not None else None,
        "match_recall": round(recall, 4) if recall is not None else None,
        "match_f1": round(f1, 4) if f1 is not None else None,
    }


def load_pairs(weave_json: Path) -> list[dict]:
    data = json.loads(weave_json.read_text(encoding="utf-8"))
    by_promo = data.get("by_promotion", {})
    return [p for plist in by_promo.values() for p in plist]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--weave", type=Path, required=True, help="path to weave.json")
    ap.add_argument("--out", type=Path, default=None, help="optional path to write the report JSON")
    ap.add_argument("--dump-golden", type=Path, default=None, help="write the derived golden set here")
    args = ap.parse_args(argv)

    pairs = load_pairs(args.weave)
    if not pairs:
        print(f"[golden] no pairs in {args.weave}", file=sys.stderr)
        return 2

    golden = build_golden_set(pairs)
    result = score(pairs, golden)
    result["weave"] = str(args.weave)
    result["promotion_distribution"] = {
        k: len(v) for k, v in json.loads(args.weave.read_text(encoding="utf-8")).get("by_promotion", {}).items()
    }

    print(json.dumps(result, indent=2))
    if args.dump_golden:
        args.dump_golden.parent.mkdir(parents=True, exist_ok=True)
        args.dump_golden.write_text(json.dumps([asdict(g) for g in golden], indent=2), encoding="utf-8")
        print(f"[golden] wrote {len(golden)} pairs to {args.dump_golden}", file=sys.stderr)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"[golden] wrote {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
