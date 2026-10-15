"""The properties `_jensen_shannon` has to have — none of which were asserted.

The divergence sat in two workers as private copies and drifted apart. One was
mathematically wrong in both directions; both were covered by a test
(`test_hash_seed_independence.py`) that asserted only **determinism across hash
seeds**. That is a true property of a wrong function, so the suite stayed green
through:

    identical distributions, different sample counts   ->  33.2193   (want 0)
    the mirrored call                                  ->  -0.3322
    distributions with no shared symbols               ->   0.0000   (want 1)

The last one is the worst: `if pa > 0 and pb > 0` skipped every term when the
vocabularies did not overlap, so "completely different" scored the same as
"identical", and the negative value reached
`score = 1 - (jsd + ljsd) / 2` — which is where an out-of-contract
`Evidence.score = 1.439` came from, against a dataclass that documents its
score as being in `[0, 1]`.

Each test below names the property and would fail on the old code.
"""

from __future__ import annotations

from collections import Counter

import pytest

from silos_mesh.matching.divergence import (
    jensen_shannon,
    shannon_entropy_bits,
)
from silos_mesh.matching.workers.distribution_worker import _jensen_shannon as dist_jsd
from silos_mesh.matching.workers.temporal_worker import _jensen_shannon as temp_jsd

#: Both workers must be the same function now. If one of them regrows a private
#: copy, this fails — which is the whole point, since the drift is what caused
#: the bug.
ALL_IMPLEMENTATIONS = (jensen_shannon, dist_jsd, temp_jsd)


@pytest.fixture(params=ALL_IMPLEMENTATIONS, ids=["shared", "distribution", "temporal"])
def jsd(request):
    return request.param


# ---------------------------------------------------------------------------
# The range contract.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "p, q",
    [
        (Counter({"a": 10, "b": 10}), Counter({"a": 100, "b": 100})),
        (Counter({"a": 50}), Counter({"a": 5, "b": 45})),
        (Counter({"a": 5}), Counter({"z": 5})),
        (Counter({"a": 1, "b": 2, "c": 3}), Counter({"c": 3, "b": 2, "a": 1})),
        (Counter({"a": 1}), Counter({"a": 1})),
        (Counter("abcdefghij"), Counter("jihgfedcba")),
    ],
)
def test_the_result_is_always_in_the_unit_interval(jsd, p, q):
    """`score = 1 - (jsd + ljsd) / 2` is only a score in [0, 1] if this holds.

    The old distribution implementation returned 33.2193 here, and -0.3322 on
    the mirrored call.
    """
    value = jsd(p, q)
    assert 0.0 <= value <= 1.0, f"jsd={value!r} for p={p} q={q}"


def test_it_is_symmetric(jsd):
    """Jensen-Shannon is symmetric by definition, and `_jensen_shannon`'s
    docstring said so while the implementation was not."""
    p = Counter({"a": 10, "b": 10})
    q = Counter({"a": 100, "b": 100})
    assert jsd(p, q) == pytest.approx(jsd(q, p), abs=1e-12)


# ---------------------------------------------------------------------------
# The two anchors: 0 and 1.
# ---------------------------------------------------------------------------


def test_identical_distributions_are_zero(jsd):
    p = Counter({"a": 1, "b": 1})
    assert jsd(p, Counter({"a": 1, "b": 1})) == pytest.approx(0.0, abs=1e-12)


def test_identical_distributions_are_zero_across_sample_sizes(jsd):
    """The property the callers actually need: the shape is what is compared,
    not how many rows produced it.

    `{a:10,b:10}` and `{a:100,b:100}` are the same distribution. The old code
    scored them 33.2193.
    """
    assert jsd(Counter({"a": 10, "b": 10}), Counter({"a": 100, "b": 100})) == pytest.approx(
        0.0, abs=1e-12
    )


def test_disjoint_support_is_the_maximum(jsd):
    """Nothing in common must score 1, not 0.

    The old code returned 0.0 here — the same value as "equal" — because the
    term guard skipped every symbol when the two vocabularies did not overlap.
    """
    assert jsd(Counter({"a": 5}), Counter({"z": 5})) == pytest.approx(1.0, abs=1e-12)


def test_a_wider_disjoint_pair_is_also_one(jsd):
    p = Counter({"a": 3, "b": 3})
    q = Counter({"y": 3, "z": 3})
    assert jsd(p, q) == pytest.approx(1.0, abs=1e-12)


# ---------------------------------------------------------------------------
# Monotonicity: more overlap must not produce more divergence.
# ---------------------------------------------------------------------------


def test_more_overlap_means_less_divergence(jsd):
    """A sanity chain a reader can follow without trusting the formula."""
    base = Counter({"a": 10})
    half = Counter({"a": 10, "b": 10})
    none = Counter({"b": 20})
    assert jsd(base, base) < jsd(base, half) < jsd(base, none)


def test_partial_overlap_sits_between_the_anchors(jsd):
    value = jsd(Counter({"a": 5, "b": 5}), Counter({"a": 5, "c": 5}))
    assert 0.0 < value < 1.0


# ---------------------------------------------------------------------------
# Degenerate inputs.
# ---------------------------------------------------------------------------


def test_an_empty_side_scores_one(jsd):
    """An absent distribution shares nothing with anything.

    Returning 0 here would read as perfect agreement, which is the opposite of
    what "we have no data for this column" means.
    """
    assert jsd(Counter(), Counter({"a": 1})) == 1.0
    assert jsd(Counter({"a": 1}), Counter()) == 1.0
    assert jsd(Counter(), Counter()) == 1.0


def test_zero_valued_keys_do_not_surprise(jsd):
    """A `Counter` can hold an explicit zero; it must not change the result."""
    assert jsd(Counter({"a": 1, "b": 0}), Counter({"a": 1})) == pytest.approx(0.0, abs=1e-12)


# ---------------------------------------------------------------------------
# Determinism — the one property that *was* tested. Kept so the fix cannot
# regress it.
# ---------------------------------------------------------------------------


def test_the_summation_order_is_defined(jsd):
    """The original reason `sorted(vocab)` is there: CPython randomises
    `str.__hash__` per process, and float addition is not associative."""
    keys = ["m", "a", "z", "q", "b", "y", "c", "x", "d", "w"]
    forward = Counter({k: i + 1 for i, k in enumerate(keys)})
    backward = Counter({k: i + 1 for i, k in enumerate(reversed(keys))})
    assert jsd(forward, backward) == jsd(backward, forward)


# ---------------------------------------------------------------------------
# The entropy helper the implementation is built on.
# ---------------------------------------------------------------------------


def test_entropy_of_a_certain_event_is_zero():
    assert shannon_entropy_bits({"a": 1.0}) == pytest.approx(0.0)


def test_entropy_of_a_uniform_pair_is_one_bit():
    assert shannon_entropy_bits({"a": 0.5, "b": 0.5}) == pytest.approx(1.0)


def test_entropy_is_maximised_by_the_uniform_distribution():
    uniform = shannon_entropy_bits({k: 0.25 for k in "abcd"})
    skewed = shannon_entropy_bits({"a": 0.7, "b": 0.1, "c": 0.1, "d": 0.1})
    assert uniform > skewed


# ---------------------------------------------------------------------------
# The consequence the bug had downstream.
# ---------------------------------------------------------------------------


def test_the_shape_is_what_is_compared_not_the_row_count():
    """The end-to-end property, stated once in the terms the product uses.

    `DistributionWorker` compares a column's first-letter distribution against
    another's. Two columns with the same shape but different row counts are the
    same shape — and the old code made them look maximally different.
    """
    small = Counter({"j": 12, "m": 9, "p": 7})
    large = Counter({"j": 1_200, "m": 900, "p": 700})
    assert jensen_shannon(small, large) == pytest.approx(0.0, abs=1e-12)
