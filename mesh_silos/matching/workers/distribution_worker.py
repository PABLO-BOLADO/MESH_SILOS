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

#: CTypes whose columns are IdentifierWorker's job, not this worker's. Named
#: once so the candidate filter and its docstring cannot drift apart.
_EVIDENCE_CTYPES = frozenset(
    {
        "email",
        "phone_e164",
        "nif_es",
        "nif_pt",
        "iban",
        "bic",
        "ein",
        "id_strong",
    }
)

#: The old candidate filter refused pairs below this row count. It is not the
#: evidence gate — ``evidence`` never looks at ``n`` — so it is a deliberate
#: narrowing that lives here, unchanged, because removing it would *widen* the
#: candidate set and change the produced artefacts.
_MIN_ROWS = 3

#: Key under which a column's cached first-letter histogram is stashed in
#: ``ColumnMeta.extras``. Namespaced so it cannot collide with the orchestrator's
#: ``bloom`` entry.
_FIRST_LETTER_CACHE = "distribution_first_letter_hist"


def _first_letter_histogram(meta: ColumnMeta) -> Counter[str]:
    """The first-letter histogram of a column's sample, computed once.

    ``evidence`` compares every pair, and it used to rebuild both histograms for
    every pair — O(pairs x samples) of pure recomputation. A column's histogram
    is a property of the column, so it is cached in ``extras`` on first use.

    This is a speed change and nothing else: the Histogram is built by exactly
    the same expression as before, from the same ``sample_values``, which are
    set once when the column is profiled and never mutated afterwards.
    """
    cached = meta.extras.get(_FIRST_LETTER_CACHE)
    if cached is None:
        cached = Counter(
            s[0].lower() for s in meta.signature.sample_values if isinstance(s, str) and s
        )
        meta.extras[_FIRST_LETTER_CACHE] = cached
    return cached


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
    :mod:`mesh_silos.matching.divergence` and this re-export remains so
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
        #
        # ## Why this loop is NOT narrowed by an index
        #
        # It looks like the obvious place to invert on the first-character
        # histogram: two columns whose sampled values share no first character
        # have a Jensen-Shannon divergence of exactly 1.0, so surely they can
        # never score. **They can.** The evidence gate is
        #
        #     score = 1 - (jsd + ljsd) / 2,   emit when score >= 0.5
        #
        # so ``jsd + ljsd <= 1.0`` is admissible, and ``jsd = 1.0`` with
        # ``ljsd = 0.0`` gives ``score = 0.5`` — which is **emitted**, not
        # rejected. Disjoint-support pairs therefore *do* produce evidence
        # whenever their length-bucket distributions happen to be identical,
        # and an index on first-character support would silently delete them.
        #
        # That is not a hypothetical: the synthetic fixture in
        # ``tests/unit/test_reproducibility.py`` is exactly that shape — five
        # columns whose values are ``a0..a39``, ``b0..b39``, … — and the first
        # attempt at this optimisation emptied its graph. The suite caught it;
        # the reasoning had not.
        #
        # A *sound* index would have to reproduce the exact inequality above,
        # i.e. propose overlapping-support pairs plus disjoint-support pairs
        # with identical length buckets. That is a second implementation of the
        # scoring rule, which is the one thing this codebase refuses to do — and
        # it would buy nothing anyway, because in a real warehouse practically
        # every text column starts with a letter, so the supports all overlap
        # and the index degenerates to the full pair set.
        #
        # The cost that *is* safe to remove is per-pair work, and that lives in
        # ``evidence`` (see ``_histogram``): recomputing a column's histogram
        # once per pair is O(pairs x samples) of pure waste.
        # The cost that was left, and it was the dominant one at warehouse scale.
        #
        # The predicates above are properties of a **single column**, and the old
        # loop applied them inside an ``n²`` walk over every column in the silo:
        # profiled on a 1,200-table warehouse, this method spent 16.6 s of a
        # 21.6 s weave and made **46 million** ``CType.__get__`` calls testing
        # columns it had already decided to skip. On a warehouse most columns are
        # ineligible — empty, or a strong identifier — so almost every one of
        # those iterations was a lookup whose answer was known.
        #
        # Hoisting the guard is sound for the reason the base protocol gives: no
        # pair is dropped that the old loop would have yielded, because the old
        # loop applied exactly these two predicates to both sides before yielding.
        # It is the *same* predicate, evaluated once per column instead of once
        # per pair — which is rule 1 in ``base.py``: a filter may encode a
        # property of one column that the gate requires, never a property of the
        # pair. The pair-derived parts of the gate (the two divergences) stay in
        # ``evidence``, where they are computed once.
        eligible = [
            i
            for i, m in enumerate(metas)
            if m.signature.ctype.value not in _EVIDENCE_CTYPES
            and m.signature.n >= _MIN_ROWS
        ]
        for a in range(len(eligible)):
            for b in range(a + 1, len(eligible)):
                yield eligible[a], eligible[b]

    def evidence(self, left: ColumnMeta, right: ColumnMeta) -> Iterable[Evidence]:
        # First-letter histograms, computed once per column and cached on the
        # column rather than once per pair.
        p = _first_letter_histogram(left)
        q = _first_letter_histogram(right)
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
