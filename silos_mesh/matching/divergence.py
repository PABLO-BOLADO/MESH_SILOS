"""Jensen-Shannon divergence, in the one place that has it.

## Why this module exists

Two workers need the same statistic — `DistributionWorker` on first-letter
frequency, `TemporalWorker` on month buckets — and each had grown its own
private copy. They had **drifted apart**, and only one of them was correct:

* `temporal_worker.py` carried a correct implementation wrapped in about
  fifteen lines of dead code (`# placeholder`, `# suppress`) left over from an
  edit: a local `out` accumulated a value and was thrown away, and a nested
  `kl` closure was defined and never called.
* `distribution_worker.py` carried an incorrect one. Its inner `kl` closed over
  the *outer* totals, so `kl(q, p)` divided `q` by `p`'s total and `p` by
  `q`'s. Measured consequences on the synthetic bank:

      same distribution, different sample count   jsd(p,q)=33.2193  jsd(q,p)=-0.3322
      disjoint support ({a:5} vs {z:5})           jsd(p,q)= 0.0000

  Both are wrong in the worst direction. Two identical distributions must score
  0 and scored 33.2; two distributions with no shared symbols must score 1 (the
  maximum) and scored 0, because the term guard `if pa > 0 and pb > 0` skipped
  every symbol when the vocabularies did not overlap — so "utterly different"
  was indistinguishable from "identical". And the negative value propagated
  into `score = 1 - (jsd + ljsd) / 2`, which is where the out-of-contract
  `Evidence.score = 1.439` in the artefacts came from (`Evidence` documents its
  score as being in `[0, 1]`).

Nothing caught either. `tests/unit/test_hash_seed_independence.py` does import
`_jensen_shannon` from both modules, but it asserts only that the value is
**identical across hash seeds** — a determinism property, which both versions
satisfied. A test can assert something true and still not assert the thing that
matters; that is the lesson this file is the residue of.

## The definition used

    JSD(P, Q) = H(M) - (H(P) + H(Q)) / 2,   M = (P + Q) / 2

with `H` the Shannon entropy in base 2, which puts the result in `[0, 1]`
without a clamp: `0` when the distributions are equal, `1` when their supports
are disjoint. Writing it as entropies rather than as two KL terms avoids the
`0 * log 0` handling entirely and makes the symmetry structural instead of
something to remember.

Inputs are `Counter`s of **raw counts** and are normalised here, so two
distributions with the same shape and different sample sizes compare equal —
which is the property the caller wants and the one the old code violated.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Iterable

__all__ = ["jensen_shannon", "shannon_entropy_bits"]


def _normalise(counts: Counter[str]) -> dict[str, float]:
    total = sum(counts.values())
    if total <= 0:
        return {}
    return {k: c / total for k, c in counts.items() if c > 0}


def shannon_entropy_bits(probs: dict[str, float]) -> float:
    """``-sum(p log2 p)`` over an already-normalised distribution."""
    return -sum(p * math.log2(p) for p in probs.values() if p > 0.0)


def jensen_shannon(p: Counter[str], q: Counter[str]) -> float:
    """Divergence between two count dictionaries, in ``[0.0, 1.0]``.

    ``0.0`` means the two describe the same distribution — regardless of how
    many samples each was built from. ``1.0`` means their supports do not
    overlap at all.

    Returns ``1.0`` when either side is empty: an absent distribution carries
    no information in common with anything, and returning ``0.0`` there would
    read as perfect agreement.

    The summation runs over a **sorted** vocabulary. CPython randomises
    ``str.__hash__`` per process, so a set-ordered sum produced a
    hash-seed-dependent last bit; sorting makes the result bit-identical rather
    than merely close, which is what `artefacts.sha256` needs. That fix was
    already here and is preserved — it was the only thing the old tests
    checked, so it is the one thing worth not breaking.
    """
    probs_p = _normalise(p)
    probs_q = _normalise(q)
    if not probs_p or not probs_q:
        return 1.0

    vocab = sorted(set(probs_p) | set(probs_q))
    mean = {v: 0.5 * (probs_p.get(v, 0.0) + probs_q.get(v, 0.0)) for v in vocab}

    h_mean = shannon_entropy_bits(mean)
    h_p = shannon_entropy_bits({v: probs_p[v] for v in vocab if v in probs_p})
    h_q = shannon_entropy_bits({v: probs_q[v] for v in vocab if v in probs_q})

    # Floating point can put this a few ULP outside the range on distributions
    # that sit exactly on a boundary, and a caller comparing to 0.0 or 1.0
    # should not have to know that. The clamp is on the *rounded* error, not a
    # substitute for correct arithmetic.
    return min(1.0, max(0.0, h_mean - 0.5 * (h_p + h_q)))


def jensen_shannon_over(samples_a: Iterable[str], samples_b: Iterable[str]) -> float:
    """Convenience wrapper that builds the counters for you."""
    return jensen_shannon(
        Counter(s for s in samples_a if s),
        Counter(s for s in samples_b if s),
    )
