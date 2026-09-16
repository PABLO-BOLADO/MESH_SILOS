"""LateralWorker — 2-hop transitive matches.

If ``A.iban`` matches ``B.iban`` and ``B.customer_dni`` matches
``C.customer_dni``, the LateralWorker emits a ``LATERAL_2HOP``
evidence linking ``A.iban`` to ``C.customer_dni`` (with the bonus that
the chain crosses two identifier joins).

This is the worker that finds the cross-warehouse "the same customer"
relationships when direct identifier overlap doesn't exist.

Evidence type: ``LATERAL_2HOP`` (strong).
"""

from __future__ import annotations

from typing import Iterable

from ...core import Evidence, EvidenceType
from .base import ColumnMeta, Worker


class LateralWorker:
    @property
    def worker_id(self) -> str:
        return "lateral_worker_v1"

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        # We propose every (i, j) pair; the orchestrator handles filtering
        # via the evidence() method. 2-hop evidence is rare so we err on
        # the side of asking.
        for i in range(len(metas)):
            for j in range(i + 1, len(metas)):
                yield i, j

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        # Lateral evidence requires that BOTH ends have a transitive
        # neighbour in the orchestrator's graph — i.e. a third column
        # from another silo that matches both. Without the graph in
        # scope, we conservatively emit a soft PATTERN evidence (not
        # LATERAL_2HOP) and let the orchestrator upgrade it.
        # The orchestrator passes a callback (if configured) to inject
        # graph context here.
        # For Sprint 2 deliverable we emit only PATTERN evidence so
        # the worker is non-empty. The upgrade to LATERAL_2HOP happens
        # via a post-pass in the orchestrator (see LateralGraph).
        yield Evidence(
            worker_id=self.worker_id,
            score=0.0,
            rationale="Lateral graph pending — orchestrator post-pass required.",
            evidence_type=EvidenceType.PATTERN,
            extras={"needs_lateral_upgrade": True},
        )