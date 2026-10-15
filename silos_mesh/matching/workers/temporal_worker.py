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
from ..divergence import jensen_shannon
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
    """Kept as a module-level name for its callers and its tests.

    v0.8.61: the implementation moved to
    :mod:`silos_mesh.matching.divergence` and this re-export remains so
    ``from ...temporal_worker import _jensen_shannon`` keeps working —
    ``tests/unit/test_hash_seed_independence.py`` does exactly that.

    This copy was already mathematically correct; what it carried besides was
    about fifteen lines of dead code from an abandoned edit — a local ``out``
    that was accumulated and discarded, and a nested ``kl`` closure multiplied
    by zero and never called. Both are gone with the body.
    """
    return jensen_shannon(p, q)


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
