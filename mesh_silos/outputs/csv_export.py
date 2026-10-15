"""CSV exporter for the promoted crosswalk."""

from __future__ import annotations

import csv
from pathlib import Path

from ..core import CandidatePair

_FIELDS = [
    "promotion",
    "direction",
    "best_score",
    "left_silo",
    "left_schema",
    "left_asset",
    "left_column",
    "right_silo",
    "right_schema",
    "right_asset",
    "right_column",
    "evidence_count",
    "evidence_summary",
]


def write_crosswalk_csv(pairs: list[CandidatePair], out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=_FIELDS)
        w.writeheader()
        for p in pairs:
            types = [e.evidence_type.value for e in p.evidence]
            summary = "+".join(types) if types else "∅"
            w.writerow(
                {
                    "promotion": p.promotion,
                    "direction": p.direction or "",
                    "best_score": f"{p.best_score:.3f}",
                    "left_silo": p.left.silo,
                    "left_schema": p.left.schema,
                    "left_asset": p.left.asset,
                    "left_column": p.left.column,
                    "right_silo": p.right.silo,
                    "right_schema": p.right.schema,
                    "right_asset": p.right.asset,
                    "right_column": p.right.column,
                    "evidence_count": len(p.evidence),
                    "evidence_summary": summary,
                }
            )
    return out_path
