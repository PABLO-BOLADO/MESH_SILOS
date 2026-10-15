"""LateralWorker — shared-shape corroboration between column pairs.

**What this worker is not.** The name and the original docstring here
promised a two-hop transitive traversal: "if ``A.iban`` matches
``B.iban`` and ``B.customer_dni`` matches ``C.customer_dni`` then emit
``LATERAL_2HOP`` linking ``A.iban`` to ``C.customer_dni``". That was
never implemented, and the code said so only in a comment while the
docstring kept the promise. The prose was the bug: a reader could
reasonably believe lateral traversal existed.

It does not exist now either, and this docstring will not claim it
does. Two reasons:

* A real traversal needs the orchestrator's partially-built evidence
  graph, which the :class:`~mesh_silos.matching.workers.base.Worker`
  protocol does not expose to ``evidence()``. Wiring that in is a
  protocol change, not a worker change.
* ``EvidenceType.LATERAL_2HOP`` was **deleted** in v0.7.5 precisely
  because it sat in ``STRONG_EVIDENCE`` while no worker could ever
  emit it — a declared strong signal that never fires inflates the
  promotion table and tells the reader the tool does something it
  does not. Re-adding it would let a pair promote to ``MATCH`` on a
  traversal alone, which is a promotion-policy change well outside
  this worker's remit.

**What it does instead.** A weak, honest structural check: two columns
that share an observable shape signal — same detected type, overlapping
value-length range — corroborate each other slightly, and the
corroboration is scored by how much of the length range actually
overlaps.

**Why the previous version was worse than nothing.** It yielded an
ungated ``PATTERN`` evidence with ``score=0.0`` for *every* pair —
measured at 595 of 595 pairs on a real run, 595 of 1103 evidence
records in total. ``PATTERN`` is a MEDIUM evidence type, so its only
effect was to supply the second medium the promotion rules require:
any pair that drew one other medium, *including a low-confidence
SEMANTIC verdict*, was promoted to ``CANDIDATE_LIKELY``. That is not a
corroborating witness, it is a witness that always says yes with
value zero. It made the medium gate meaningless.

Evidence type: ``PATTERN`` (medium), and **only when the gate passes**.
"""

from __future__ import annotations

from typing import Iterable, Optional

from ...core import CType, Evidence, EvidenceType
from .base import ColumnMeta, pairs_with_equal_key


class LateralWorker:
    """Emit ``PATTERN`` only for pairs with a real shared shape signal.

    Silence is the default: for most column pairs this worker has
    nothing to say, and saying so is the correct behaviour for a
    medium-evidence type whose whole job is to mean something.
    """

    @property
    def worker_id(self) -> str:
        return "lateral_worker_v1"

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        """Propose pairs that share a detected column type.

        Narrowing here (rather than proposing all pairs and discarding
        inside :meth:`evidence`) keeps the worker honest: the type check
        is a property of the pair, known before scoring, so there is no
        reason to submit pairs that provably cannot pass the gate.

        The narrowing is now done by an inverted index on the CType rather
        than by testing every pair, because :func:`_shared_shape` requires
        ``left.signature.ctype is right.signature.ctype`` **and neither to be
        ``UNKNOWN``** — both are properties of a single column, so a pair whose
        two columns sit in different buckets cannot pass the gate and cannot
        be lost by never being proposed. The length-range part of the gate is
        deliberately *not* used to narrow: it is applied per pair inside the
        gate, and folding a tolerance into the index is how a sound filter
        quietly becomes an unsound one.

        ``UNKNOWN`` columns are dropped up front for the same reason —
        ``_shared_shape`` refuses them even against another ``UNKNOWN``.
        """
        eligible = [i for i, m in enumerate(metas) if m.signature.ctype is not CType.UNKNOWN]
        keys = [metas[i].signature.ctype for i in eligible]
        for a, b in pairs_with_equal_key(keys):
            yield eligible[a], eligible[b]

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        # The same gate the candidate filter uses. Re-checking here is
        # deliberate: ``evidence()`` is a public entry point, and a
        # medium-evidence type that can be talked into emitting must
        # not be.
        score = _shared_shape(left, right)
        if score is None:
            # No shared type or no usable length range: nothing to say.
            return
        yield Evidence(
            worker_id=self.worker_id,
            score=score,
            rationale=(
                f"Lateral shape corroboration: both columns detect as "
                f"{left.signature.ctype.value} and their value-length "
                f"ranges overlap ({left.signature.min_len}-"
                f"{left.signature.max_len} vs {right.signature.min_len}-"
                f"{right.signature.max_len})."
            ),
            evidence_type=EvidenceType.PATTERN,
            extras={
                "lateral_gate": "shared_ctype_and_length",
                "left_ctype": left.signature.ctype.value,
                "right_ctype": right.signature.ctype.value,
            },
        )


# ---------------------------------------------------------------------------
# Internals.
# ---------------------------------------------------------------------------


def _shared_shape(left: ColumnMeta, right: ColumnMeta) -> Optional[float]:
    """Overlap score if the pair shares a real signal, else ``None``.

    The single gate, used by both :meth:`LateralWorker.candidates` and
    :meth:`LateralWorker.evidence` so the two can never disagree.

    ``CType.UNKNOWN`` never qualifies — not even against another
    UNKNOWN — because "we could not identify this column" is not a
    shared signal, and treating it as one would reintroduce exactly the
    always-yes witness this worker used to be.
    """
    ctype = left.signature.ctype
    if ctype is CType.UNKNOWN or ctype is not right.signature.ctype:
        return None
    return _length_overlap(left, right)


def _length_overlap(left: ColumnMeta, right: ColumnMeta) -> Optional[float]:
    """Fraction of the combined length span shared by both columns.

    Returns ``None`` when the two columns have no usable length
    information (both ranges empty/degenerate), which the caller
    treats as "no evidence". Returns a strictly positive float
    otherwise; ``0.0`` would be a blank assertion in disguise.
    """
    lo = max(left.signature.min_len, right.signature.min_len)
    hi = min(left.signature.max_len, right.signature.max_len)
    if hi <= 0 or lo > hi:
        return None
    span = max(left.signature.max_len, right.signature.max_len)
    if span <= 0:
        return None
    overlap = (hi - lo + 1) / span
    return overlap if overlap > 0.0 else None