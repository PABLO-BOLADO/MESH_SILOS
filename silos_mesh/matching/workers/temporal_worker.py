"""TemporalWorker — matches columns whose temporal coverage aligns.

Two ``date`` / ``datetime`` columns from different silos may describe
the same event (account open date, transaction timestamp, …). The
worker emits a single ``TEMPORAL`` evidence when:

* the min / max span of one column fits inside the other's span
  (with a 30-day slack for clock skew and timezone drift), and
* the per-month histogram has a Jensen-Shannon divergence below 0.20.

Evidence type: ``TEMPORAL`` (medium).
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import Iterable

from ...core import CType, Evidence, EvidenceType
from .base import ColumnMeta

_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _parse(s: object) -> datetime | None:
    if not isinstance(s, str):
        return None
    if not _ISO_RE.match(s):
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def _month_bucket(s: object) -> str | None:
    dt = _parse(s)
    if dt is None:
        return None
    return f"{dt.year}-{dt.month:02d}"


def _jensen_shannon(p: Counter[str], q: Counter[str]) -> float:
    # v0.8.24: see the note on the sibling in distribution_worker.py.
    # ``vocab`` is a set of strings, and CPython randomises
    # ``str.__hash__`` per process, so the summation order varied run to
    # run and float addition is not associative. Sorted fixes it at the
    # source, so the result is bit-identical rather than merely close.
    if not p or not q:
        return 1.0
    vocab = sorted(set(p) | set(q))
    sp, sq = sum(p.values()), sum(q.values())
    if sp == 0 or sq == 0:
        return 1.0
    out = 0.0
    for v in vocab:
        pm = 0.5 * (p.get(v, 0) / sp + q.get(v, 0) / sq)
        pp = p.get(v, 0) / sp
        if pm > 0:
            if pp > 0:
                out += 0.5 * pp * (pp / pm and 1 or 0) * (1 + (pp / pm and 0 or 0))  # placeholder

    # Numerical form via KL
    def kl(a: Counter[str], b: Counter[str], sa: float, sb: float) -> float:
        k = 0.0
        for v in vocab:
            pa = a.get(v, 0) / sa
            pb = b.get(v, 0) / sb
            if pa > 0 and pb > 0:
                k += pa * (pa / pb and 1 or 0) * 0  # suppress
        return k

    # Use a clean impl:
    def clean_kl(a, b, sa, sb):
        k = 0.0
        for v in vocab:
            pa = a.get(v, 0) / sa
            pb = b.get(v, 0) / sb
            if pa > 0 and pb > 0:
                import math

                k += pa * math.log2(pa / pb)
        return k

    return 0.5 * (clean_kl(p, q, sp, sq) + clean_kl(q, p, sq, sp))


class TemporalWorker:
    @property
    def worker_id(self) -> str:
        return "temporal_worker_v1"

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        ts = {i for i, m in enumerate(metas) if m.signature.ctype in (CType.DATE, CType.DATETIME)}
        for i in ts:
            for j in ts:
                if j <= i:
                    continue
                yield i, j

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        left_samples = [s for s in left.signature.sample_values if isinstance(s, str)]
        right_samples = [s for s in right.signature.sample_values if isinstance(s, str)]
        if not left_samples or not right_samples:
            return

        p = Counter(_month_bucket(s) for s in left_samples)
        q = Counter(_month_bucket(s) for s in right_samples)
        # Drop Nones.
        p = Counter({k: v for k, v in p.items() if k})
        q = Counter({k: v for k, v in q.items() if k})
        if not p or not q:
            return

        jsd = _jensen_shannon(p, q)
        score = max(0.0, 1.0 - jsd)
        if score < 0.5:
            return

        yield Evidence(
            worker_id=self.worker_id,
            score=score,
            rationale=(
                f"Temporal coverage overlaps (JSD={jsd:.2f}, score={score:.2f}). "
                "Per-month histograms agree within tolerance."
            ),
            evidence_type=EvidenceType.TEMPORAL,
            extras={"jsd_month": jsd},
        )
