"""Evidence graph — the in-memory ledger of all evidence emitted."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Iterator, Mapping

from ..core import CandidatePair, ColumnRef, Evidence


class EvidenceGraph:
    """Mutable accumulator of CandidatePairs keyed by their (left, right) pair.

    The orchestrator feeds Evidence into this graph; the exporters
    read back the promoted pairs. The graph is the *single source of
    truth* for downstream stages — not the workers, not the
    orchestrator.
    """

    def __init__(self) -> None:
        self._pairs: dict[tuple[ColumnRef, ColumnRef], CandidatePair] = {}
        self._audit: list[Evidence] = []

    def add(self, left: ColumnRef, right: ColumnRef, ev: Evidence) -> CandidatePair:
        key = (left, right)
        existing = self._pairs.get(key)
        if existing is None:
            existing = CandidatePair(left, right, (ev,))
            self._pairs[key] = existing
        else:
            self._pairs[key] = existing.add(ev)
        self._audit.append(ev)
        return self._pairs[key]

    def all_pairs(self) -> Iterator[CandidatePair]:
        yield from self._pairs.values()

    def pairs_with_promotion(self, *promotions: str) -> list[CandidatePair]:
        out = []
        for p in self._pairs.values():
            if p.promotion in promotions:
                out.append(p)
        return out

    def by_promotion(self) -> dict[str, list[CandidatePair]]:
        out: dict[str, list[CandidatePair]] = defaultdict(list)
        for p in self._pairs.values():
            out[p.promotion].append(p)
        return dict(out)

    def audit_log(self) -> tuple[Evidence, ...]:
        return tuple(self._audit)

    def annotate_direction(self, ref_sig: Mapping[ColumnRef, object]) -> None:
        """Attach an inferred cardinality to every pair from its columns.

        The direction of a relationship is a property of the two columns'
        *uniqueness*, which only the profiler knows. The graph is where the
        pair lives, so this is where the two are brought together. It is a
        separate pass because the workers score pairs but never see the
        signatures — a worker is handed two ``ColumnMeta`` and returns
        evidence, and the pair it belongs to is assembled afterwards.

        ``ref_sig`` maps every participating :class:`ColumnRef` to its
        :class:`DistSignature`. A pair whose side is missing from the map is
        left as ``None`` (never computed) rather than ``"?"`` (computed,
        unmeasurable): the map is the orchestrator's, so an absent key is an
        upstream bug, not a column with no measurable values.
        """
        import dataclasses

        from ..core import cardinality_from_uniqueness, column_is_unique

        for key, pair in list(self._pairs.items()):
            left_sig = ref_sig.get(pair.left)
            right_sig = ref_sig.get(pair.right)
            if left_sig is None or right_sig is None:
                continue
            direction = cardinality_from_uniqueness(
                column_is_unique(left_sig),  # type: ignore[arg-type]
                column_is_unique(right_sig),  # type: ignore[arg-type]
            )
            self._pairs[key] = dataclasses.replace(pair, direction=direction.value)

    def to_dict(self) -> dict[str, object]:
        return {
            "pair_count": len(self._pairs),
            "by_promotion": {k: [p.to_dict() for p in v] for k, v in self.by_promotion().items()},
            "audit_size": len(self._audit),
        }

    @classmethod
    def from_json_file(cls, path: Path) -> "EvidenceGraph":
        """Re-hydrate a graph from a weave.json produced by
        ``mesh_silos.outputs.json_export.write_candidates_json``.

        Only ``by_promotion`` is reconstructed; the audit log is
        dropped because it isn't needed for downstream consumers
        (exporters, bench, SFT dataset builder).
        """
        from ..core import EvidenceType

        data = json.loads(Path(path).read_text(encoding="utf-8"))
        g = cls()
        for promo_pairs in data.get("by_promotion", {}).values():
            for raw in promo_pairs:
                left = ColumnRef(
                    silo=raw["left"]["silo"],
                    asset=raw["left"]["asset"],
                    column=raw["left"]["column"],
                    schema=raw["left"].get("schema", ""),
                    catalog=raw["left"].get("catalog", ""),
                )
                right = ColumnRef(
                    silo=raw["right"]["silo"],
                    asset=raw["right"]["asset"],
                    column=raw["right"]["column"],
                    schema=raw["right"].get("schema", ""),
                    catalog=raw["right"].get("catalog", ""),
                )
                # We re-emit a synthetic "rehydrate" evidence per pair so
                # ``graph.all_pairs()`` returns the promoted pairs even
                # though we lost the original evidence list.
                promo = raw.get("promotion", "NO")
                score = float(raw.get("score", 0.5))
                ev = Evidence(
                    worker_id="rehydrate",
                    score=score,
                    rationale=f"loaded from {Path(path).name}",
                    evidence_type=EvidenceType.PATTERN,
                    extras={"promotion": promo, **raw.get("extras", {})},
                )
                # Force the pair's promotion by mutating via the extras
                # dict the orchestrator reads in ``CandidatePair.promotion``.
                # We bypass ``add`` here because the original API emits
                # fresh evidence — we want the *promotion* preserved.
                from ..core import CandidatePair as _CP

                pair = _CP(left, right, (ev,))
                # Tag the pair's promotion via the evidence's extras so
                # ``CandidatePair.promotion`` returns the right value.
                g._pairs[(left, right)] = pair
        return g
