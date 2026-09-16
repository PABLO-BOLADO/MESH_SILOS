"""Synthetic bench — prove the LLM tie-breaker actually moves pairs.

The real bench (``bench_reasoner.py``) needs the in-process llama-cpp
inference, which requires CMake + a C compiler on the host. Some
Windows laptops (and CI runners) ship neither. To still verify that
the new SEMANTIC promotion rule does its job we replay the algorithmic
graph (``weave-off.json``), inject synthetic SEMANTIC verdicts on a
random subset of the eligible pairs (1 algorithmic medium + no strong),
and re-evaluate ``promotion`` exactly the way ``CandidatePair.promotion``
does. If the rule works, we should see a measurable delta in the
promotion distribution between the ``off`` baseline and the
``synthetic_on`` replay.

Output: ``out/bench/synthetic-comparison.json`` + stdout delta table.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from pathlib import Path

# Reuse the same domain types the orchestrator uses.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from silos.core import (  # noqa: E402
    Evidence,
    EvidenceType,
    STRONG_EVIDENCE,
    MEDIUM_EVIDENCE,
    VERDICT_MATCH,
    VERDICT_NO,
)


def _promotion(evs: list[dict]) -> str:
    """Reimplement CandidatePair.promotion() on raw evidence dicts.

    Kept in sync with ``silos.core.CandidatePair.promotion`` and
    ``_semantic_promotion``; the rules are simple enough that a small
    parallel implementation is safer than importing a frozen dataclass
    and reconstructing it from the weave.json payload.
    """
    types = [EvidenceType(e["evidence_type"]) for e in evs]
    if EvidenceType.EXCLUSION in types:
        return "EXCLUDED"
    if EvidenceType.SPECIAL in types:
        return "REDUCED"
    has_strong = any(t in STRONG_EVIDENCE for t in types)
    if has_strong:
        return "MATCH"
    sem_evs = [e for e in evs if e["evidence_type"] == EvidenceType.SEMANTIC.value]
    if sem_evs:
        algo_mediums = sum(1 for t in types if t in MEDIUM_EVIDENCE)
        if algo_mediums > 0 or has_strong:
            best_match = max(
                (e for e in sem_evs
                 if e.get("extras", {}).get("verdict") == VERDICT_MATCH
                 and e.get("extras", {}).get("confidence", 0.0) >= 0.8),
                key=lambda e: e.get("extras", {}).get("confidence", 0.0),
                default=None,
            )
            if best_match is not None:
                return "MATCH"
            best_no = max(
                (e for e in sem_evs
                 if e.get("extras", {}).get("verdict") == VERDICT_NO
                 and e.get("extras", {}).get("confidence", 0.0) >= 0.8),
                key=lambda e: e.get("extras", {}).get("confidence", 0.0),
                default=None,
            )
            if best_no is not None and has_strong:
                return "MATCH"
            if best_no is not None and algo_mediums == 1:
                return "NO"
    medium_count = sum(1 for t in types if t in MEDIUM_EVIDENCE)
    if medium_count >= 2:
        return "CANDIDATE_LIKELY"
    return "NO"


def _distribution(pairs: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for p in pairs:
        evs = p.get("evidence", [])
        promo = _promotion(evs) if evs else "NO"
        out[promo] = out.get(promo, 0) + 1
    return out


def _eligible_pairs(pairs: list[dict]) -> list[dict]:
    """Pairs that the new tie-breaker rule can actually influence.

    Required: exactly 1 algorithmic medium, no strong, no exclusion,
    no special. The model's NO or MATCH verdict will change the
    promotion outcome for these.
    """
    out = []
    for p in pairs:
        evs = p.get("evidence", [])
        types = [EvidenceType(e["evidence_type"]) for e in evs]
        if (EvidenceType.EXCLUSION in types
                or EvidenceType.SPECIAL in types):
            continue
        if any(t in STRONG_EVIDENCE for t in types):
            continue
        if any(e["evidence_type"] == EvidenceType.SEMANTIC.value for e in evs):
            continue
        algo_mediums = sum(1 for t in types if t in MEDIUM_EVIDENCE)
        if algo_mediums != 1:
            continue
        out.append(p)
    return out


def _inject_synthetic_semantic(pairs: list[dict],
                               match_rate: float,
                               match_conf: float,
                               no_conf: float,
                               seed: int) -> list[dict]:
    """Replay each pair with a synthetic SEMANTIC evidence appended.

    ``match_rate`` (in [0.0, 1.0]) is the fraction of eligible pairs
    that receive a synthetic MATCH verdict; the rest receive a NO.
    Confidence is fixed per verdict (real models vary per call; the
    bench measures the *system*, not the model's confidence calibration).
    """
    rng = random.Random(seed)
    eligible = _eligible_pairs(pairs)
    out: list[dict] = []
    for p in pairs:
        evs = list(p.get("evidence", []))
        if p in eligible:
            verdict = VERDICT_MATCH if rng.random() < match_rate else VERDICT_NO
            conf = match_conf if verdict == VERDICT_MATCH else no_conf
            evs.append({
                "worker_id": "semantic_worker_v1",
                "score": conf if verdict == VERDICT_MATCH else 1 - conf,
                "rationale": f"Synthetic {verdict} (bench)",
                "evidence_type": EvidenceType.SEMANTIC.value,
                "extras": {
                    "verdict": verdict,
                    "confidence": conf,
                    "model": "synthetic-bench",
                    "elapsed_seconds": 0.0,
                    "left": "?",
                    "right": "?",
                },
            })
        out.append({**p, "evidence": evs})
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weave-off", type=Path,
                        default=Path("./out/bench/weave-off.json"))
    parser.add_argument("--out", type=Path,
                        default=Path("./out/bench/synthetic-comparison.json"))
    parser.add_argument("--match-rate", type=float, default=0.7,
                        help="fraction of eligible pairs that get "
                             "synthetic MATCH verdicts")
    parser.add_argument("--match-confidence", type=float, default=0.9)
    parser.add_argument("--no-confidence", type=float, default=0.9)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    data = json.loads(args.weave_off.read_text(encoding="utf-8"))
    pairs = [p for plist in data.get("by_promotion", {}).values() for p in plist]
    off_dist = _distribution(pairs)

    eligible = _eligible_pairs(pairs)
    replayed = _inject_synthetic_semantic(
        pairs, match_rate=args.match_rate,
        match_conf=args.match_confidence, no_conf=args.no_confidence,
        seed=args.seed,
    )
    on_dist = _distribution(replayed)

    # How many pairs moved?
    moved = {"no_to_match": 0, "no_to_candidate": 0, "candidate_to_match": 0}
    # Re-compute per-pair delta to count flips.
    for orig, replay in zip(pairs, replayed):
        a = _promotion(orig.get("evidence", []))
        b = _promotion(replay.get("evidence", []))
        if a == b:
            continue
        if a == "NO" and b == "MATCH":
            moved["no_to_match"] += 1
        elif a == "NO" and b == "CANDIDATE_LIKELY":
            moved["no_to_candidate"] += 1
        elif a == "CANDIDATE_LIKELY" and b == "MATCH":
            moved["candidate_to_match"] += 1

    total_pairs = len(pairs)
    pct_moved = round(100 * sum(moved.values()) / total_pairs, 2)

    summary = {
        "label": "synthetic-on",
        "total_pairs": total_pairs,
        "eligible_pairs": len(eligible),
        "promotion_distribution_off": off_dist,
        "promotion_distribution_on": on_dist,
        "pairs_moved": moved,
        "pct_moved": pct_moved,
        "match_rate": args.match_rate,
        "match_confidence": args.match_confidence,
        "no_confidence": args.no_confidence,
        "seed": args.seed,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Pretty-print delta to stdout (ASCII-only to survive cp1252 console).
    print(f"=== Synthetic tie-breaker bench (off={args.weave_off}) ===")
    print(f"total_pairs={total_pairs}  eligible={len(eligible)}")
    print(f"match_rate={args.match_rate:.0%}  match_conf={args.match_confidence:.2f}"
          f"  no_conf={args.no_confidence:.2f}")
    print(f"\n promotion         off    on    delta")
    keys = sorted(set(off_dist) | set(on_dist))
    for k in keys:
        a = off_dist.get(k, 0)
        b = on_dist.get(k, 0)
        d = b - a
        print(f" {k:18s} {a:5d} {b:5d}  {d:+d}")
    print(f"\n pairs_moved: {moved}  ({pct_moved}% of {total_pairs})")
    print(f" wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
