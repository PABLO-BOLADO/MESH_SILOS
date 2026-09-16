"""Evidence graph — the in-memory ledger of all evidence emitted."""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Iterator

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
            if p.promotion() in promotions:
                out.append(p)
        return out

    def by_promotion(self) -> dict[str, list[CandidatePair]]:
        out: dict[str, list[CandidatePair]] = defaultdict(list)
        for p in self._pairs.values():
            out[p.promotion()].append(p)
        return dict(out)

    def audit_log(self) -> tuple[Evidence, ...]:
        return tuple(self._audit)

    def to_dict(self) -> dict[str, object]:
        return {
            "pair_count": len(self._pairs),
            "by_promotion": {
                k: [p.to_dict() for p in v]
                for k, v in self.by_promotion().items()
            },
            "audit_size": len(self._audit),
        }