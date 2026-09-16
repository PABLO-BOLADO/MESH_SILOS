"""SemanticWorker — calls the local European LLM for ambiguous pairs.

The other workers (Identifier, Distribution, Temporal, Lateral,
Structural) emit evidence with deterministic scores. They can
disagree on a pair (e.g. Distribution says "different first-letter
profile" but Identifier says "both look like IBANs"). The
SemanticWorker is the tie-breaker: for pairs the orchestrator
flags as ``CANDIDATE_LIKELY``, it asks the local LLM (see
``silos.slm.reasoner``) whether the two columns really represent
the same real-world entity.

Output
------
* ``MATCH`` verdict -> emits an ``SEMANTIC`` evidence with the
  model confidence as the score. The orchestrator's promotion
  rules (§6) accept this as promotion to ``MATCH`` when paired
  with one corroborating worker.
* ``NO`` verdict -> emits an ``SEMANTIC`` evidence with
  score = 1 - confidence. Promotes the pair to ``NO`` when the
  other workers are weak.
* ``UNCERTAIN`` -> no evidence emitted; the pair's promotion
  stays whatever the algorithmic workers decided.

Graceful degradation
--------------------
If the model server is unreachable, the worker emits nothing and
logs a warning once. The orchestrator never blocks on LLM
availability.
"""

from __future__ import annotations

import logging
import threading
from typing import Iterable, Optional

from ...core import Evidence, EvidenceType
from ...slm.reasoner import (
    VERDICT_UNCERTAIN,
    DisabledReasoner,
    ReasonerUnavailable,
    SemanticReasoner,
    SemanticVerdict,
)
from .base import ColumnMeta

logger = logging.getLogger(__name__)


class SemanticWorker:
    """Optional LLM-backed tie-breaker.

    Wired in by the orchestrator AFTER the algorithmic workers
    have computed their evidence; we only see pairs that already
    scored ``CANDIDATE_LIKELY`` so we don't waste tokens on pairs
    the algorithm already ruled on.
    """

    def __init__(self, reasoner: Optional[SemanticReasoner] = None,
                 *, max_calls_per_run: int | None = None) -> None:
        import os as _os
        if max_calls_per_run is None:
            max_calls_per_run = int(_os.environ.get("SILOS_LLM_MAX_CALLS", "256"))
        self._reasoner = reasoner or self._auto_pick()
        self._max_calls = max_calls_per_run
        self._calls = 0
        self._warned_unavailable = False
        self._lock = threading.Lock()

    @property
    def worker_id(self) -> str:
        return "semantic_worker_v1"

    @staticmethod
    def _auto_pick():
        import os
        if os.environ.get("SILOS_LLM_DISABLED") == "1":
            return DisabledReasoner()
        return SemanticReasoner()

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        """All (i, j) pairs where i < j.

        The orchestrator then asks each worker for evidence on those
        pairs — including us, the semantic tie-breaker. We cap the
        enumeration at ``max_candidates`` to avoid O(n²) blow-up on
        large column sets (the actual LLM call rate is bounded by
        ``max_calls_per_run`` in :meth:`evidence`).
        """
        # Local import so this module stays importable without numpy.
        from itertools import combinations
        # ``max_candidates`` defaults to 4× max_calls_per_run so we
        # never run out of pairs to consider.
        cap = max(self._max_calls * 4, 256)
        out = []
        for i, j in combinations(range(len(metas)), 2):
            out.append((i, j))
            if len(out) >= cap:
                break
        return iter(out)

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        """Ask the reasoner for a verdict; yield 0 or 1 evidence records."""
        with self._lock:
            if self._calls >= self._max_calls:
                return
            self._calls += 1

        ctx = self._ctx_for(left, right)
        try:
            verdict = self._reasoner.reason(ctx["left"], ctx["right"])
        except ReasonerUnavailable as e:
            if not self._warned_unavailable:
                logger.warning("semantic reasoner unavailable: %s", e)
                self._warned_unavailable = True
            return
        except Exception as e:  # noqa: BLE001 - never break the pipeline
            logger.warning("semantic reasoner error: %s", e)
            return

        # Drop UNCERTAIN to avoid diluting the graph; the orchestrator's
        # promotion rules treat absence-of-evidence as "no opinion".
        if verdict.verdict == VERDICT_UNCERTAIN:
            return

        yield self._evidence_from_verdict(left, right, verdict)

    # ---- internals ---------------------------------------------------------

    @staticmethod
    def _ctx_for(left: ColumnMeta, right: ColumnMeta) -> dict:
        return {
            "left": {
                "silo": left.asset.silo,
                "asset": left.asset.name,
                "column": left.column,
                "header": left.header,
                "ctype": left.signature.ctype.value,
                "samples": left.signature.sample_redacted,
            },
            "right": {
                "silo": right.asset.silo,
                "asset": right.asset.name,
                "column": right.column,
                "header": right.header,
                "ctype": right.signature.ctype.value,
                "samples": right.signature.sample_redacted,
            },
        }

    @staticmethod
    def _evidence_from_verdict(left: ColumnMeta, right: ColumnMeta,
                               v: SemanticVerdict) -> Evidence:
        # The orchestrator reads ``score`` for promotion. For MATCH we use
        # the confidence directly; for NO we use 1 - confidence (so a
        # high-confidence NO still produces strong negative evidence).
        if v.verdict == "MATCH":
            score = v.confidence
            rationale = f"SemanticWorker: {v.rationale}"
        elif v.verdict == "NO":
            score = 1.0 - v.confidence
            rationale = f"SemanticWorker: {v.rationale}"
        else:
            score = 0.5
            rationale = f"SemanticWorker uncertain: {v.rationale}"
        return Evidence(
            worker_id="semantic_worker_v1",
            score=score,
            rationale=rationale,
            evidence_type=EvidenceType.SEMANTIC,
            extras={
                "verdict": v.verdict,
                "confidence": v.confidence,
                "model": v.extras.get("model", "?"),
                "elapsed_seconds": round(v.elapsed_seconds, 3),
                "left": f"{left.asset.silo}.{left.asset.name}.{left.column}",
                "right": f"{right.asset.silo}.{right.asset.name}.{right.column}",
            },
        )
