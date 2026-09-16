"""Unit tests for :mod:`silomap.core`."""

from __future__ import annotations

import unittest

from silomap.core import (
    CType,
    EXCLUDED_PATTERNS,
    Evidence,
    EvidenceType,
    PII,
    CandidatePair,
    ColumnRef,
    DistSignature,
    STRONG_EVIDENCE,
    MEDIUM_EVIDENCE,
)


def _ev(t: EvidenceType, score: float = 1.0, worker: "str | None" = None) -> Evidence:
    return Evidence(
        worker_id=worker or f"w-{t.value}",
        score=score,
        rationale=f"unit-test {t}",
        evidence_type=t,
    )


class TestCorePromotion(unittest.TestCase):
    """Master-prompt §6 promotion rules."""

    def setUp(self) -> None:
        self.left = ColumnRef(silo="A", asset="t1", column="c")
        self.right = ColumnRef(silo="B", asset="t2", column="d")

    def test_strong_evidence_promotes_to_match(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.IDENTIFIER),),
        )
        self.assertEqual(p.promotion(), "MATCH")
        self.assertTrue(p.has_strong)
        self.assertEqual(p.medium_count, 0)

    def test_two_medium_promotes_to_candidate_likely(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.DISTRIBUTION), _ev(EvidenceType.PATTERN)),
        )
        self.assertEqual(p.promotion(), "CANDIDATE_LIKELY")
        self.assertEqual(p.medium_count, 2)

    def test_one_medium_does_not_promote(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.DISTRIBUTION),),
        )
        self.assertEqual(p.promotion(), "NO")

    def test_no_evidence_does_not_promote(self):
        p = CandidatePair(self.left, self.right)
        self.assertEqual(p.promotion(), "NO")
        self.assertEqual(p.best_score, 0.0)

    def test_payroll_evidence_short_circuits_to_excluded(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.IDENTIFIER), _ev(EvidenceType.EXCLUSION)),
        )
        self.assertEqual(p.promotion(), "EXCLUDED")

    def test_special_evidence_short_circuits_to_reduced(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.SPECIAL),),
        )
        self.assertEqual(p.promotion(), "REDUCED")

    def test_strong_set_contains_expected(self):
        self.assertIn(EvidenceType.IDENTIFIER, STRONG_EVIDENCE)
        self.assertIn(EvidenceType.FK_STRUCTURAL, STRONG_EVIDENCE)
        self.assertNotIn(EvidenceType.DISTRIBUTION, STRONG_EVIDENCE)

    def test_medium_set_contains_expected(self):
        self.assertIn(EvidenceType.DISTRIBUTION, MEDIUM_EVIDENCE)
        self.assertIn(EvidenceType.EMBEDDING, MEDIUM_EVIDENCE)
        self.assertNotIn(EvidenceType.IDENTIFIER, MEDIUM_EVIDENCE)


class TestCandidatePairSerialisation(unittest.TestCase):
    """Round-trip evidence + pair dicts."""

    def setUp(self) -> None:
        self.left = ColumnRef(silo="bank_es", asset="customers_es", column="email")
        self.right = ColumnRef(silo="bank_pt", asset="clientes_pt", column="email")

    def test_evidence_round_trip(self):
        ev = _ev(EvidenceType.IDENTIFIER, 0.92, worker="identifier_worker_v1")
        payload = ev.to_dict()
        self.assertEqual(payload["evidence_type"], "IDENTIFIER")
        self.assertEqual(payload["score"], 0.92)
        again = Evidence.from_dict(payload)
        self.assertEqual(ev, again)

    def test_pair_round_trip(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.IDENTIFIER), _ev(EvidenceType.PATTERN, score=0.7)),
        )
        again = CandidatePair.from_dict(p.to_dict())
        self.assertEqual(p, again)
        self.assertEqual(again.promotion(), p.promotion())

    def test_best_score(self):
        p = CandidatePair(self.left, self.right, (
            _ev(EvidenceType.DISTRIBUTION, score=0.4),
            _ev(EvidenceType.IDENTIFIER, score=1.0),
        ))
        self.assertEqual(p.best_score, 1.0)


class TestDistSignatureSerialisation(unittest.TestCase):

    def test_round_trip(self):
        sig = DistSignature(
            n=10, n_null=2, n_uniq_estimate=8, lang="en",
            pii=PII.MEDIUM, ctype=CType.EMAIL,
            min_len=5, max_len=20,
            sample_redacted=("a@b.com", "c@d.com"),
        )
        again = DistSignature.from_dict(sig.to_dict())
        self.assertEqual(sig, again)


class TestExclusionCatalogue(unittest.TestCase):
    """The hard-exclusion catalogue from MASTER_PROMPT §2.6 must not be empty."""

    def test_payroll_patterns_present(self):
        # At least the explicit Spanish and English stems.
        self.assertIn("nomina", EXCLUDED_PATTERNS)
        self.assertIn("nómina", EXCLUDED_PATTERNS)
        self.assertIn("salario", EXCLUDED_PATTERNS)
        self.assertIn("irpf", EXCLUDED_PATTERNS)
        self.assertIn("finiquito", EXCLUDED_PATTERNS)

    def test_no_payroll_keyword_in_normal_data(self):
        # The catalogue must NOT contain general-purpose identifiers.
        for forbidden in ("email", "iban", "phone", "address"):
            self.assertNotIn(forbidden, EXCLUDED_PATTERNS)


if __name__ == "__main__":
    unittest.main()