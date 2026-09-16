"""JSON exporter — full evidence graph, machine-readable."""

from __future__ import annotations

import json
from pathlib import Path

from ..matching.evidence_graph import EvidenceGraph


def write_candidates_json(graph: EvidenceGraph, out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "0.1",
        "pair_count": len(list(graph.all_pairs())),
        "by_promotion": {
            promo: [p.to_dict() for p in pairs]
            for promo, pairs in graph.by_promotion().items()
        },
        "audit_size": len(graph.audit_log()),
    }
    out_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return out_path