"""Parquet exporter for the promoted crosswalk."""

from __future__ import annotations

from pathlib import Path

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError as exc:  # pragma: no cover
    raise SystemExit("pyarrow required. Run `uv pip install pyarrow`.") from exc

from ..core import CandidatePair


def write_crosswalk_parquet(pairs: list[CandidatePair], out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    promotion = [p.promotion for p in pairs]
    direction = [p.direction or "" for p in pairs]
    best = [float(p.best_score) for p in pairs]
    left_silo = [p.left.silo for p in pairs]
    left_schema = [p.left.schema for p in pairs]
    left_asset = [p.left.asset for p in pairs]
    left_col = [p.left.column for p in pairs]
    right_silo = [p.right.silo for p in pairs]
    right_schema = [p.right.schema for p in pairs]
    right_asset = [p.right.asset for p in pairs]
    right_col = [p.right.column for p in pairs]
    ev_count = [len(p.evidence) for p in pairs]
    ev_summary = ["+".join(e.evidence_type.value for e in p.evidence) or "∅" for p in pairs]

    table = pa.table(
        {
            "promotion": pa.array(promotion, type=pa.string()),
            "direction": pa.array(direction, type=pa.string()),
            "best_score": pa.array(best, type=pa.float64()),
            "left_silo": pa.array(left_silo, type=pa.string()),
            "left_schema": pa.array(left_schema, type=pa.string()),
            "left_asset": pa.array(left_asset, type=pa.string()),
            "left_column": pa.array(left_col, type=pa.string()),
            "right_silo": pa.array(right_silo, type=pa.string()),
            "right_schema": pa.array(right_schema, type=pa.string()),
            "right_asset": pa.array(right_asset, type=pa.string()),
            "right_column": pa.array(right_col, type=pa.string()),
            "evidence_count": pa.array(ev_count, type=pa.int64()),
            "evidence_summary": pa.array(ev_summary, type=pa.string()),
        }
    )
    pq.write_table(table, out_path)
    return out_path
