"""The one invariant every candidate generator has to satisfy.

    ``{pairs candidates() yields}  ⊇  {pairs evidence() has something to say about}``

``candidates()`` exists to let a worker skip work. It may therefore propose
pairs that come to nothing — that is allowed and unavoidable for a medium
worker — but it may **never** omit a pair that would have produced evidence.
An omission is invisible: nothing errors, nothing logs, the run just quietly
finds fewer matches, and every screenshot still looks fine.

Nothing was asserting that invariant. It was asserted for one worker, in
prose, in a docstring, and the first attempt at indexing a second worker
(DistributionWorker, on first-character support) broke it — the argument was
that disjoint supports cannot score, and that argument was wrong by a factor
of two, because the gate is ``score = 1 - (jsd + ljsd)/2 >= 0.5`` and
``jsd = 1.0`` with ``ljsd = 0.0`` gives exactly ``0.5``. The only thing that
caught it was a fixture whose values are ``a0..a39``, ``b0..b39``, … living in
an unrelated reproducibility test.

So the check is brute force and it is generic: for each worker, enumerate every
pair, ask ``evidence()`` about it, and require that each productive pair was
proposed. It is cheap on these column sets and it does not care how
``candidates()`` is implemented — an index, a loop, or a lookup table. A future
"optimisation" that drops a live pair fails here with the pair named.

Where a worker's ``candidates()`` is *documented* as narrower than its
``evidence()`` — ``DistributionWorker`` refuses strong-identifier CTypes because
those belong to ``IdentifierWorker`` — the brute-force sweep is restricted to
the columns that worker claims, and that restriction is stated at the test
rather than left implicit in the code.
"""

from __future__ import annotations

from typing import Iterable

import pytest

from mesh_silos.connectors.base import SiloAsset
from mesh_silos.core import CType, DistSignature, PII
from mesh_silos.matching.workers.base import ColumnMeta, pairs_with_equal_key
from mesh_silos.matching.workers.distribution_worker import DistributionWorker
from mesh_silos.matching.workers.identifier_worker import IdentifierWorker
from mesh_silos.matching.workers.lateral_worker import LateralWorker
from mesh_silos.matching.workers.structural_worker import (
    _STRUCTURAL_CTYPES,
    StructuralWorker,
    _bloom_for,
)
from mesh_silos.matching.workers.value_overlap_worker import ValueOverlapWorker
from mesh_silos.matching.orchestrator import _BLOOM_CTYPES


def _sig(
    ctype: CType,
    samples: tuple = (),
    *,
    min_len: int = 0,
    max_len: int = 0,
    n: int = 100,
    n_uniq: int = 95,
    length_buckets: dict | None = None,
) -> DistSignature:
    return DistSignature(
        n=n,
        n_null=0,
        n_uniq_estimate=n_uniq,
        lang=None,
        pii=PII.NONE,
        ctype=ctype,
        sample_values=samples,
        min_len=min_len,
        max_len=max_len,
        length_buckets=length_buckets if length_buckets is not None else {},
    )


def _meta(
    silo: str,
    col: str,
    ctype: CType,
    samples: tuple = (),
    *,
    min_len: int = 0,
    max_len: int = 0,
    n: int = 100,
    n_uniq: int = 95,
    length_buckets: dict | None = None,
) -> ColumnMeta:
    return ColumnMeta(
        asset=SiloAsset(
            silo=silo, name="t", kind="table", columns=(col,), location="mem", row_count=n
        ),
        column=col,
        header=col,
        signature=_sig(
            ctype,
            samples,
            min_len=min_len,
            max_len=max_len,
            n=n,
            n_uniq=n_uniq,
            length_buckets=length_buckets,
        ),
    )


def _sweep(worker: object, metas: list[ColumnMeta], allowed: Iterable[int] | None = None) -> set:
    """The pairs ``evidence()`` actually has something to say about."""
    indices = list(allowed) if allowed is not None else list(range(len(metas)))
    productive = set()
    for a in range(len(indices)):
        for b in range(a + 1, len(indices)):
            i, j = indices[a], indices[b]
            if list(worker.evidence(metas[i], metas[j])):  # type: ignore[attr-defined]
                productive.add((i, j))
    return productive


def _assert_sound(worker: object, metas: list[ColumnMeta], allowed: Iterable[int] | None = None) -> set:
    productive = _sweep(worker, metas, allowed)
    proposed = set(worker.candidates(metas))  # type: ignore[attr-defined]
    missing = productive - proposed
    assert not missing, (
        f"{worker.worker_id} would never score {sorted(missing)}: evidence() "
        f"answers those pairs but candidates() never proposes them, so the "
        f"matches are lost silently. Widen candidates() or narrow evidence()."
    )
    return proposed


# --------------------------------------------------------------------------
# IdentifierWorker — equality, because the gate is a per-column attribute.
# --------------------------------------------------------------------------


class TestIdentifierWorkerIsExact:
    def _metas(self) -> list[ColumnMeta]:
        return [
            _meta("a", "email", CType.EMAIL, ("a@b.com",)),
            _meta("a", "phone", CType.PHONE_E164, ("+34666789101",)),
            _meta("b", "email", CType.EMAIL, ("c@d.com",)),
            _meta("b", "iban", CType.IBAN, ("ES9121000418450200051332",)),
            _meta("b", "iban2", CType.IBAN, ("ES7921000813610123456789",)),
            _meta("b", "weak", CType.ID_WEAK, ("1", "2", "3")),
            _meta("b", "nif", CType.NIF_ES, ("12345678Z",)),
            _meta("b", "unknown", CType.UNKNOWN, ("??",)),
        ]

    def test_sound(self):
        _assert_sound(IdentifierWorker(), self._metas())

    def test_narrower_than_all_pairs(self):
        """The point of the change: it proposes strictly less than C(n, 2)."""
        metas = self._metas()
        proposed = set(IdentifierWorker().candidates(metas))
        all_pairs = {(i, j) for i in range(len(metas)) for j in range(i + 1, len(metas))}
        assert proposed < all_pairs

    def test_the_cross_type_pairs_the_old_loop_submitted_are_gone(self):
        metas = self._metas()
        proposed = set(IdentifierWorker().candidates(metas))
        assert (0, 1) not in proposed  # email vs phone
        assert (0, 3) not in proposed  # email vs iban
        assert (0, 6) not in proposed  # email vs nif


# --------------------------------------------------------------------------
# LateralWorker — sound, and narrower than all pairs.
# --------------------------------------------------------------------------


class TestLateralWorkerIsSound:
    def _metas(self) -> list[ColumnMeta]:
        return [
            _meta("a", "dni", CType.NIF_ES, min_len=9, max_len=9),
            _meta("b", "nif", CType.NIF_ES, min_len=9, max_len=9),
            _meta("b", "long_nif", CType.NIF_ES, min_len=40, max_len=60),
            _meta("b", "city", CType.NAME, min_len=4, max_len=12),
            _meta("b", "city2", CType.NAME, min_len=5, max_len=9),
            _meta("c", "mystery", CType.UNKNOWN, min_len=4, max_len=12),
            _meta("c", "mystery2", CType.UNKNOWN, min_len=4, max_len=12),
        ]

    def test_sound(self):
        _assert_sound(LateralWorker(), self._metas())

    def test_unknown_columns_never_pair_even_with_each_other(self):
        """``_shared_shape`` refuses UNKNOWN, so the index drops those columns.

        Their two indices are 5 and 6; the gate refuses them, so this asserts
        the candidate filter agrees with the gate rather than merely that the
        pair is unproductive.
        """
        metas = self._metas()
        proposed = set(LateralWorker().candidates(metas))
        assert (5, 6) not in proposed

    def test_narrower_than_all_pairs(self):
        metas = self._metas()
        proposed = set(LateralWorker().candidates(metas))
        all_pairs = {(i, j) for i in range(len(metas)) for j in range(i + 1, len(metas))}
        assert proposed < all_pairs


# --------------------------------------------------------------------------
# DistributionWorker — the pair whose loss the suite caught.
# --------------------------------------------------------------------------


class TestDistributionWorkerIsSound:
    def test_disjoint_first_letters_still_produce_evidence(self):
        """The counter-example that killed the first-character index.

        Values ``a0..a39`` versus ``b0..b39``: the first-letter supports are
        disjoint, so the divergence is exactly 1.0 — but the length buckets are
        identical, so the combined score is exactly 0.5, and the gate emits on
        ``score >= 0.5``. An index on shared first characters would have deleted
        this pair.

        Asserted at the ``evidence()`` level so it stays true whatever
        ``candidates()`` does; ``test_sound`` below then requires that the pair
        is actually proposed.
        """
        worker = DistributionWorker()
        # Two-character values, so the length buckets are identical and the
        # length divergence is 0 — which is exactly the case the first-character
        # index would have deleted.
        buckets = {2: 40}
        left = _meta(
            "a", "a0", CType.ID_WEAK, tuple(f"a{i}" for i in range(40)), length_buckets=buckets
        )
        right = _meta(
            "b", "b0", CType.ID_WEAK, tuple(f"b{i}" for i in range(40)), length_buckets=buckets
        )
        evidence = list(worker.evidence(left, right))
        assert evidence, "the disjoint-support pair stopped producing evidence"
        assert evidence[0].score == pytest.approx(0.5)
        assert evidence[0].extras["jsd_first_letter"] == pytest.approx(1.0)
        assert evidence[0].extras["jsd_length"] == pytest.approx(0.0)

    def test_sound(self):
        worker = DistributionWorker()
        buckets = {2: 40}
        names = ("Madrid Centro", "Madrid Norte", "Madrid Sur")
        metas = [
            _meta("a", "a0", CType.ID_WEAK, tuple(f"a{i}" for i in range(40)), length_buckets=buckets),
            _meta("b", "b0", CType.ID_WEAK, tuple(f"b{i}" for i in range(40)), length_buckets=buckets),
            _meta("b", "names", CType.NAME, names),
            _meta("c", "names2", CType.NAME, names),
            _meta("c", "email", CType.EMAIL, ("a@b.com", "c@d.com", "e@f.com")),
            # Below the row floor: the pre-existing ``n >= 3`` narrowing.
            _meta("d", "rot", CType.NAME, ("x",), n=2),
        ]
        # The strong-identifier column is excluded by design (it belongs to
        # IdentifierWorker), so the sweep is restricted to the columns this
        # worker claims.
        _assert_sound(worker, metas, allowed=[0, 1, 2, 3, 5])


# --------------------------------------------------------------------------
# ValueOverlapWorker — a *negative* gate, so no value index may narrow it.
# --------------------------------------------------------------------------


class TestValueOverlapWorkerIsSound:
    def test_columns_sharing_no_value_still_produce_evidence(self):
        """The reason this worker must never be indexed on shared values.

        Two lookup dimensions that share nothing produce ``VALUE_DISJOINT`` —
        *negative* evidence, which vetoes a promotion the structural workers
        would otherwise make. A value index would drop the pair, delete the
        veto, and turn a recall optimisation into a precision bug: false
        ``MATCH``es no test would attribute to a performance change.
        """
        worker = ValueOverlapWorker()
        # 10 distinct values over 100 rows: sparse enough to be a lookup
        # dimension, and 10 >= the worker's 8-sample floor.
        left = _meta(
            "a", "country", CType.NAME, tuple(f"L{i}" for i in range(10)), n_uniq=10
        )
        right = _meta(
            "b", "country2", CType.NAME, tuple(f"R{i}" for i in range(10)), n_uniq=10
        )
        evidence = list(worker.evidence(left, right))
        assert evidence, "the zero-overlap pair stopped producing evidence"
        assert any(e.evidence_type.value == "VALUE_DISJOINT" for e in evidence), (
            "the pair stopped being reported as disjoint, so the veto on "
            "shape-only promotion would be gone"
        )

    def test_sound(self):
        worker = ValueOverlapWorker()
        metas = [
            _meta("a", "country", CType.NAME, tuple(f"L{i}" for i in range(10)), n_uniq=10),
            _meta("b", "country2", CType.NAME, tuple(f"R{i}" for i in range(10)), n_uniq=10),
            _meta("b", "country3", CType.NAME, tuple(f"L{i}" for i in range(10)), n_uniq=10),
            _meta("c", "few", CType.NAME, ("ES",)),
        ]
        _assert_sound(worker, metas)


# --------------------------------------------------------------------------
# StructuralWorker — bloom sketches, ctype-independent, so no ctype index.
# --------------------------------------------------------------------------


class TestStructuralWorkerIsSound:
    def _metas(self) -> list[ColumnMeta]:
        values = tuple(f"v{i}" for i in range(50))
        other = tuple(f"w{i}" for i in range(50))
        return [
            _meta("a", "id", CType.ID_STRONG, values),
            _meta("b", "ref", CType.ID_STRONG, values),
            _meta("b", "unrelated", CType.ID_STRONG, other),
            # A weak column, deliberately *without* a sketch: the orchestrator
            # only sketches `_BLOOM_CTYPES`, so this is the state a real run can
            # actually reach.
            _meta("c", "weak", CType.ID_WEAK, values),
        ]

    def test_sound(self):
        worker = StructuralWorker()
        metas = self._metas()
        for meta in metas:
            # The orchestrator pre-computes these; without them ``evidence``
            # cannot score and emits nothing, which would make the sweep vacuous.
            if meta.signature.ctype in _BLOOM_CTYPES:
                meta.extras["bloom"] = _bloom_for(meta.signature.sample_values)
        proposed = _assert_sound(worker, metas)
        assert proposed, "the sweep proved nothing: no pair was proposed at all"

    def test_the_strong_set_is_the_same_set_the_orchestrator_sketches(self):
        """The coupling the invariant above silently depends on.

        ``StructuralWorker.evidence`` gates on **sketch presence**, not on CType.
        So the invariant holds only because the orchestrator sketches exactly the
        columns this worker proposes. Add a CType to one set and not the other —
        a plausible local edit in either file — and the worker starts being asked
        about columns it never proposes, i.e. recall is lost with nothing logged.

        This test is the tripwire for that edit, and it is the reason
        ``_STRUCTURAL_CTYPES`` is a named constant rather than an inline tuple.
        """
        assert _STRUCTURAL_CTYPES == _BLOOM_CTYPES

    def test_an_unsketched_column_cannot_be_productive(self):
        """Why the equal-sets invariant is sufficient, not merely necessary.

        With no sketch, ``evidence`` returns before scoring, so a column outside
        the two sets contributes nothing and dropping it from ``candidates``
        cannot lose a pair. Asserted rather than assumed, because if
        ``evidence`` ever gained a sketch-free scoring path the invariant would
        need re-deriving.
        """
        worker = StructuralWorker()
        metas = self._metas()
        for meta in metas:
            if meta.signature.ctype in _BLOOM_CTYPES:
                meta.extras["bloom"] = _bloom_for(meta.signature.sample_values)
        weak = 3
        for i in range(len(metas)):
            if i == weak:
                continue
            assert list(worker.evidence(metas[i], metas[weak])) == []


# --------------------------------------------------------------------------
# The helper itself.
# --------------------------------------------------------------------------


class TestEqualKeyHelper:
    def test_matches_all_pairs_restricted_to_equal_keys(self):
        import random

        rng = random.Random(20261015)
        for _ in range(200):
            keys = [rng.choice("abc") for _ in range(rng.randint(0, 8))]
            expected = {
                (i, j)
                for i in range(len(keys))
                for j in range(i + 1, len(keys))
                if keys[i] == keys[j]
            }
            assert set(pairs_with_equal_key(keys)) == expected

    def test_yields_in_ascending_pair_order(self):
        keys = ["b", "a", "b", "a", "b", "a"]
        pairs = list(pairs_with_equal_key(keys))
        assert pairs == sorted(pairs)

    def test_does_not_enumerate_the_last_bucket_once_per_bucket(self):
        """The late-binding defect, pinned.

        An inline generator expression closed over the loop variable, so every
        stream enumerated the final bucket and the others vanished — two buckets
        of two columns yielded nothing at all. A test that only checked "some
        pairs came out" would have passed on a three-bucket case.
        """
        assert list(pairs_with_equal_key(["a", "b", "a", "b"])) == [(0, 2), (1, 3)]
        assert list(pairs_with_equal_key(["a", "a", "a"])) == [(0, 1), (0, 2), (1, 2)]

    def test_degenerate_inputs(self):
        assert list(pairs_with_equal_key([])) == []
        assert list(pairs_with_equal_key(["only"])) == []
        assert list(pairs_with_equal_key([1, 2, 3])) == []
