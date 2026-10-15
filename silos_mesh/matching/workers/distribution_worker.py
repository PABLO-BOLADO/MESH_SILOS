"""DistributionWorker — matches columns that share similar value-shape.

Two columns whose distributions of length / prefix / first-letter /
digit-ratio / entropy agree *plausibly* represent the same concept,
even when their CType is too weak to count as ``IDENTIFIER``.

Evidence type: ``DISTRIBUTION`` (medium).
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Iterable

from ...core import Evidence, EvidenceType
from ..divergence import jensen_shannon
from .base import ColumnMeta


def _normalised_entropy(samples: Iterable[str]) -> float:
    counts: Counter[str] = Counter()
    for s in samples:
        if not s:
            continue
        counts[s[0].lower()] += 1
    total = sum(counts.values())
    if total == 0:
        return 0.0
    h = 0.0
    for c in counts.values():
        p = c / total
        h -= p * math.log2(p)
    # Normalise against log2(26) for letters.
    return h / math.log2(26) if counts else 0.0


def _jensen_shannon(p: Counter[str], q: Counter[str]) -> float:
    """Kept as a module-level name for its callers and its tests.

    v0.8.61: the implementation moved to
    :mod:`silos_mesh.matching.divergence` and this re-export remains so
    ``from ...distribution_worker import _jensen_shannon`` keeps working —
    ``tests/unit/test_hash_seed_independence.py`` does exactly that.

    The local version it replaced was wrong, and wrong in both directions:
    its inner KL closed over the outer totals, so ``kl(q, p)`` divided each
    side by the other side's total. Measured: two *identical* distributions
    scored 33.2193 (and -0.3322 for the mirrored call), and two distributions
    with **no shared symbols** scored 0.0 — indistinguishable from equal —
    because the ``if pa > 0 and pb > 0`` guard skipped every term when the
    vocabularies did not overlap. The negative half then reached
    ``score = 1 - (jsd + ljsd) / 2``, which is where the out-of-contract
    ``Evidence.score = 1.439`` came from.
    """
    return jensen_shannon(p, q)


class DistributionWorker:
    """Promotes pairs with matching content distributions.

    Two columns with a Jensen-Shannon divergence under 0.15 in their
    first-letter histograms, similar length buckets and similar
    digit-ratios emit a single ``DISTRIBUTION`` evidence at score
    ``1.0 - jsd``. The orchestrator's promotion rules (§6) accept
    two such evidences as ``CANDIDATE_LIKELY`` and one corroborated by
    SLM-1 as ``CANDIDATE_LIKELY``.
    """

    @property
    def worker_id(self) -> str:
        return "distribution_worker_v1"

    def candidates(self, metas: list[ColumnMeta]) -> Iterable[tuple[int, int]]:
        # Distribution is medium-strength; we propose pairs only when both
        # columns are string-like. Skip numeric-only and identifier-only —
        # those are the IdentifierWorker's job.
        for i, a in enumerate(metas):
            if a.signature.ctype.value in (
                "email",
                "phone_e164",
                "nif_es",
                "nif_pt",
                "iban",
                "bic",
                "ein",
                "id_strong",
            ):
                continue
            for j in range(i + 1, len(metas)):
                b = metas[j]
                if b.signature.ctype.value in (
                    "email",
                    "phone_e164",
                    "nif_es",
                    "nif_pt",
                    "iban",
                    "bic",
                    "ein",
                    "id_strong",
                ):
                    continue
                if a.signature.n < 3 or b.signature.n < 3:
                    continue
                yield i, j

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        # First-letter histograms.
        p: Counter[str] = Counter()
        q: Counter[str] = Counter()
        for s in left.signature.sample_values:
            if isinstance(s, str) and s:
                p[s[0].lower()] += 1
        for s in right.signature.sample_values:
            if isinstance(s, str) and s:
                q[s[0].lower()] += 1
        if not p or not q:
            return

        jsd = _jensen_shannon(p, q)
        # Length-bucket similarity.
        lk = set(left.signature.length_buckets) | set(right.signature.length_buckets)
        if lk:
            lp = {k: left.signature.length_buckets.get(k, 0) for k in lk}
            rq = {k: right.signature.length_buckets.get(k, 0) for k in lk}
            ljsd = _jensen_shannon(Counter(lp), Counter(rq))
        else:
            ljsd = 1.0

        # Combine the two — both must agree.
        score = max(0.0, 1.0 - (jsd + ljsd) / 2.0)
        if score < 0.5:
            return

        yield Evidence(
            worker_id=self.worker_id,
            score=score,
            rationale=(
                f"Content distributions agree: first-letter JSD={jsd:.2f}, "
                f"length-bucket JSD={ljsd:.2f}, combined score={score:.2f}."
            ),
            evidence_type=EvidenceType.DISTRIBUTION,
            extras={"jsd_first_letter": jsd, "jsd_length": ljsd},
        )
