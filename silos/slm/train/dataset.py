"""Generate the SFT dataset from the multi-vertical fixture.

The orchestrator already produces a ``weave.json`` with promotion
labels for every pair. We turn those pairs into chat-format
training examples for the SLM:

  system:  <the reasoner's system prompt>
  user:    <build_reasoning_prompt(left, right)>
  assistant: VERDICT: <promotion>
            CONFIDENCE: <algorithmic score>
            RATIONALE: <evidence summary>

The dataset is balanced by oversampling rare classes (NO and
UNCERTAIN/CANDIDATE_LIKELY are far more frequent than MATCH in
realistic data, which biases the model toward MATCH).

Output: a JSONL file at ``<output>/dataset.jsonl`` and a
manifest.json with class counts.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from ...matching.evidence_graph import EvidenceGraph
from ...slm.reasoner import build_reasoning_prompt


# Map orchestrator promotion -> reasoner verdict.
PROMOTION_TO_VERDICT = {
    "MATCH": "MATCH",
    "CANDIDATE_LIKELY": "UNCERTAIN",
    "NO": "NO",
    "REDUCED": "UNCERTAIN",
    "EXCLUDED": "NO",
}


def _promotion_to_score(promotion: str) -> float:
    """Map promotion to a stable [0.0, 1.0] confidence for the SFT label."""
    return {
        "MATCH": 0.92,
        "CANDIDATE_LIKELY": 0.55,
        "NO": 0.86,
        "REDUCED": 0.5,
        "EXCLUDED": 0.95,
    }.get(promotion, 0.5)


def _evidence_summary(pair) -> str:
    """One-line rationale summarising the algorithmic evidence."""
    evidences = getattr(pair, "evidence", None) or []
    if not evidences:
        return "sin evidencia algorítmica"
    bits = []
    for ev in evidences[:3]:
        bits.append(f"{ev.evidence_type.value}={ev.score:.2f}")
    return "; ".join(bits)


def _meta_to_ctx(meta) -> dict:
    """Build the reasoner-context dict from either a ColumnMeta or a ColumnRef.

    ``EvidenceGraph.all_pairs()`` returns :class:`ColumnRef` (no
    signature). The orchestrator itself passes :class:`ColumnMeta`
    with the full distribution signature. We handle both shapes
    so the dataset builder works regardless of which one the caller
    holds.
    """
    if hasattr(meta, "asset") and hasattr(meta.asset, "silo"):
        # ColumnMeta path
        asset_name = meta.asset.name
        silo = meta.asset.silo
        header = meta.header
        ctype = meta.signature.ctype.value
        samples = tuple(meta.signature.sample_redacted or ())
    else:
        # ColumnRef path (from EvidenceGraph)
        asset_name = meta.asset
        silo = meta.silo
        header = meta.column  # no header info available; use column name
        ctype = "unknown"
        samples = ()
    return {
        "silo": silo,
        "asset": asset_name,
        "column": meta.column,
        "header": header,
        "ctype": ctype,
        "samples": samples,
    }


def graph_to_examples(graph: EvidenceGraph) -> Iterable[dict]:
    """Yield SFT examples from an evidence graph."""
    for pair in graph.all_pairs():
        verdict = PROMOTION_TO_VERDICT.get(pair.promotion, "UNCERTAIN")
        msgs = build_reasoning_prompt(_meta_to_ctx(pair.left), _meta_to_ctx(pair.right))
        assistant = (
            f"VERDICT: {verdict}\n"
            f"CONFIDENCE: {_promotion_to_score(pair.promotion):.2f}\n"
            f"RATIONALE: {_evidence_summary(pair)}"
        )
        yield {
            "messages": msgs + [{"role": "assistant", "content": assistant}],
            "label": verdict,
            "left_silo": pair.left.silo,
            "right_silo": pair.right.silo,
            "promotion": pair.promotion,
        }


@dataclass
class DatasetStats:
    total: int
    per_label: dict[str, int]
    per_pair_origin: dict[str, int]

    def to_dict(self) -> dict:
        return {
            "total": self.total,
            "per_label": self.per_label,
            "per_pair_origin": self.per_pair_origin,
        }


def balance_dataset(examples: list[dict], *, target_per_label: int = 1000,
                    seed: int = 20260301) -> list[dict]:
    """Oversample / undersample to hit ``target_per_label`` per verdict."""
    rng = random.Random(seed)
    by_label: dict[str, list[dict]] = {}
    for ex in examples:
        by_label.setdefault(ex["label"], []).append(ex)
    out: list[dict] = []
    for label, items in by_label.items():
        if len(items) >= target_per_label:
            out.extend(rng.sample(items, target_per_label))
        else:
            # Oversample with replacement (round-robin).
            copies = target_per_label // len(items)
            remainder = target_per_label - copies * len(items)
            out.extend(items * copies)
            out.extend(rng.sample(items, remainder))
    rng.shuffle(out)
    return out


def write_dataset(examples: list[dict], out_dir: Path) -> DatasetStats:
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / "dataset.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as f:
        for ex in examples:
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")
    counts = Counter(ex["label"] for ex in examples)
    origins = Counter(f"{ex['left_silo']} <-> {ex['right_silo']}" for ex in examples)
    stats = DatasetStats(
        total=len(examples),
        per_label=dict(counts),
        per_pair_origin=dict(origins),
    )
    (out_dir / "manifest.json").write_text(
        json.dumps(stats.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return stats


def build_dataset(graph: EvidenceGraph, out_dir: Path, *,
                  target_per_label: int = 1000,
                  balance: bool = True) -> DatasetStats:
    """High-level entry point: graph -> balanced SFT dataset on disk."""
    examples = list(graph_to_examples(graph))
    if balance:
        examples = balance_dataset(examples, target_per_label=target_per_label)
    return write_dataset(examples, out_dir)
