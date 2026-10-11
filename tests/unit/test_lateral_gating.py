"""LateralWorker must stay silent when it has nothing to say.

The original implementation yielded ``PATTERN`` (a MEDIUM evidence
type) with ``score=0.0`` for **every** pair — measured at 595 of 595
pairs, 595 of 1103 evidence records on a real run. Its only effect was
to supply the second medium the promotion rules need, so any pair with
one other medium (including a low-confidence ``SEMANTIC`` verdict) was
promoted to ``CANDIDATE_LIKELY`` by a witness that had observed
nothing.

The worker now emits only when the two columns share an observable
shape signal, and scores it by how much of the length range overlaps.
"""

from __future__ import annotations

import unittest

from silos_mesh.connectors.base import SiloAsset
from silos_mesh.core import PII, CType, DistSignature, EvidenceType
from silos_mesh.matching.workers.base import ColumnMeta
from silos_mesh.matching.workers.lateral_worker import LateralWorker


def _meta(silo: str, col: str, ctype: CType, *, min_len: int = 0,
          max_len: int = 0, samples: tuple = ()) -> ColumnMeta:
    return ColumnMeta(
        asset=SiloAsset(silo=silo, name="t", kind="table", columns=(col,),
                        location="mem", row_count=len(samples)),
        column=col, header=col,
        signature=DistSignature(n=len(samples), n_null=0,
                                n_uniq_estimate=len(samples), lang=None,
                                pii=PII.NONE, ctype=ctype,
                                min_len=min_len, max_len=max_len,
                                sample_values=samples),
    )


def _iban(silo: str, col: str, lo: int = 24, hi: int = 24) -> ColumnMeta:
    return _meta(silo, col, CType.IBAN, min_len=lo, max_len=hi,
                 samples=("ES7621000418401234560123",))


def _money(silo: str, col: str) -> ColumnMeta:
    return _meta(silo, col, CType.AMOUNT, min_len=4, max_len=8,
                 samples=("1500.00", "2300.00"))


class TestLateralGate(unittest.TestCase):

    def test_emits_nothing_for_unrelated_types(self):
        """IBAN vs money — the pair the ungated version said yes to."""
        w = LateralWorker()
        self.assertEqual(list(w.evidence(_iban("a", "iban"), _money("b", "prima"))), [])

    def test_emits_nothing_without_length_information(self):
        """Same type, no length profile — nothing was actually observed."""
        w = LateralWorker()
        a = _meta("a", "x", CType.NAME, samples=("Ana", "Luis"))
        b = _meta("b", "y", CType.NAME, samples=("Ana", "Luis"))
        self.assertEqual(list(w.evidence(a, b)), [])

    def test_emits_nothing_for_unknown_type(self):
        """'could not identify this' is not a shared signal."""
        w = LateralWorker()
        a = _meta("a", "x", CType.UNKNOWN, min_len=3, max_len=9, samples=("abc",))
        b = _meta("b", "y", CType.UNKNOWN, min_len=3, max_len=9, samples=("abc",))
        self.assertEqual(list(w.evidence(a, b)), [])

    def test_emits_nothing_for_non_overlapping_lengths(self):
        w = LateralWorker()
        a = _meta("a", "x", CType.NAME, min_len=2, max_len=3, samples=("ab", "abc"))
        b = _meta("b", "y", CType.NAME, min_len=40, max_len=60, samples=("a" * 50,))
        self.assertEqual(list(w.evidence(a, b)), [])

    def test_emits_pattern_with_a_real_score_when_shapes_overlap(self):
        w = LateralWorker()
        evs = list(w.evidence(_iban("a", "iban", 24, 24), _iban("b", "cuenta", 24, 24)))
        self.assertEqual(len(evs), 1)
        self.assertIs(evs[0].evidence_type, EvidenceType.PATTERN)
        self.assertGreater(evs[0].score, 0.0,
                           "a score of 0.0 is the blank assertion this fix removed")

    def test_score_tracks_the_overlap(self):
        """A narrower shared range scores lower — the number means something."""
        w = LateralWorker()
        wide = list(w.evidence(_iban("a", "x", 20, 30), _iban("b", "y", 20, 30)))
        narrow = list(w.evidence(_iban("a", "x", 24, 30), _iban("b", "y", 24, 30)))
        self.assertGreater(wide[0].score, narrow[0].score)

    def test_candidates_only_propose_gated_pairs(self):
        w = LateralWorker()
        metas = [
            _iban("a", "iban"),
            _iban("b", "cuenta"),
            _money("a", "saldo"),
        ]
        # Only the two IBANs share a type *and* an overlapping length
        # range; the amount column is filtered from both pairs.
        self.assertEqual(list(w.candidates(metas)), [(0, 1)])

    def test_candidates_skip_a_mixed_type_pair(self):
        w = LateralWorker()
        metas = [_iban("a", "iban"), _money("b", "prima")]
        self.assertEqual(list(w.candidates(metas)), [])

    def test_not_every_pair_emits(self):
        """The blanket-yes regression, asserted directly.

        The old worker emitted for 100 % of pairs (595 of 595 on a real
        run). Over a realistic column set the gate must reject most
        pairs, because most columns genuinely differ in type.
        """
        w = LateralWorker()
        metas = [
            _meta("banco", "email", CType.EMAIL, min_len=12, max_len=20,
                  samples=("ana@example.es",)),
            _meta("banco", "saldo", CType.AMOUNT, min_len=4, max_len=8,
                  samples=("1500.00",)),
            _iban("banco", "iban"),
            _meta("banco", "alta", CType.DATE, min_len=10, max_len=10,
                  samples=("2026-01-01",)),
            _meta("seguros", "nombre", CType.NAME, min_len=5, max_len=12,
                  samples=("Ana",)),
            _meta("seguros", "cp", CType.NUMERIC, min_len=5, max_len=5,
                  samples=("28001",)),
            _meta("seguros", "notas", CType.FREE_TEXT, min_len=100, max_len=100,
                  samples=("x" * 100,)),
            _meta("seguros", "activo", CType.BOOLEAN, min_len=4, max_len=5,
                  samples=("true",)),
        ]
        all_pairs = [(i, j) for i in range(len(metas))
                     for j in range(i + 1, len(metas))]
        emitted = sum(1 for i, j in all_pairs
                      if list(w.evidence(metas[i], metas[j])))
        self.assertEqual(len(all_pairs), 28)
        self.assertLess(
            emitted, len(all_pairs) / 2,
            f"lateral emitted for {emitted} of {len(all_pairs)} pairs — "
            "the always-yes witness is back",
        )


if __name__ == "__main__":
    unittest.main()