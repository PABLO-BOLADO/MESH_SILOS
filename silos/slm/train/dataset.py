"""Generate the SFT dataset from a weave.json produced by `silos verify`.

We don't need the full EvidenceGraph to build the dataset — the
weave.json already carries the per-pair promotion. We read it
directly and turn each promoted pair into a chat-format training
example for the SLM:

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


def _rationale_for(raw: dict) -> str:
    extras = raw.get("extras") or {}
    worker = extras.get("worker", "algorithmic")
    score = raw.get("score", 0.5)
    return f"{worker} scored {float(score):.2f}"


def _pair_to_ctx(raw_left: dict, raw_right: dict) -> tuple[dict, dict]:
    """Build the reasoner context dicts from the serialised weave pair."""
    return (
        {
            "silo": raw_left["silo"],
            "asset": raw_left["asset"],
            "column": raw_left["column"],
            "header": raw_left.get("header", raw_left["column"]),
            "ctype": raw_left.get("ctype", "unknown"),
            "samples": tuple(raw_left.get("samples") or ()),
        },
        {
            "silo": raw_right["silo"],
            "asset": raw_right["asset"],
            "column": raw_right["column"],
            "header": raw_right.get("header", raw_right["column"]),
            "ctype": raw_right.get("ctype", "unknown"),
            "samples": tuple(raw_right.get("samples") or ()),
        },
    )


def weave_json_to_examples(weave_path: Path) -> Iterable[dict]:
    """Yield SFT examples from a weave.json file."""
    data = json.loads(Path(weave_path).read_text(encoding="utf-8"))
    for promo_pairs in data.get("by_promotion", {}).values():
        for raw in promo_pairs:
            promotion = raw.get("promotion", "NO")
            verdict = PROMOTION_TO_VERDICT.get(promotion, "UNCERTAIN")
            left_ctx, right_ctx = _pair_to_ctx(raw["left"], raw["right"])
            msgs = build_reasoning_prompt(left_ctx, right_ctx)
            assistant = (
                f"VERDICT: {verdict}\n"
                f"CONFIDENCE: {_promotion_to_score(promotion):.2f}\n"
                f"RATIONALE: {_rationale_for(raw)}"
            )
            yield {
                "messages": msgs + [{"role": "assistant", "content": assistant}],
                "label": verdict,
                "left_silo": raw["left"]["silo"],
                "right_silo": raw["right"]["silo"],
                "promotion": promotion,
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


def build_dataset_from_weave(weave_path: Path, out_dir: Path, *,
                             target_per_label: int = 1000,
                             balance: bool = True) -> DatasetStats:
    """High-level entry point: weave.json -> balanced SFT dataset on disk."""
    examples = list(weave_json_to_examples(weave_path))
    if balance:
        examples = balance_dataset(examples, target_per_label=target_per_label)
    return write_dataset(examples, out_dir)
