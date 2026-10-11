"""Unit tests for :mod:`silos_mesh.core`."""

from __future__ import annotations

import unittest

from silos_mesh.core import (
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
        self.assertEqual(p.promotion, "MATCH")
        self.assertTrue(p.has_strong)
        self.assertEqual(p.medium_count, 0)

    def test_two_medium_promotes_to_candidate_likely(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.DISTRIBUTION), _ev(EvidenceType.PATTERN)),
        )
        self.assertEqual(p.promotion, "CANDIDATE_LIKELY")
        self.assertEqual(p.medium_count, 2)

    def test_one_medium_does_not_promote(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.DISTRIBUTION),),
        )
        self.assertEqual(p.promotion, "NO")

    def test_no_evidence_does_not_promote(self):
        p = CandidatePair(self.left, self.right)
        self.assertEqual(p.promotion, "NO")
        self.assertEqual(p.best_score, 0.0)

    def test_payroll_evidence_short_circuits_to_excluded(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.IDENTIFIER), _ev(EvidenceType.EXCLUSION)),
        )
        self.assertEqual(p.promotion, "EXCLUDED")

    def test_special_evidence_short_circuits_to_reduced(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.SPECIAL),),
        )
        self.assertEqual(p.promotion, "REDUCED")

    def test_strong_set_contains_expected(self):
        self.assertIn(EvidenceType.IDENTIFIER, STRONG_EVIDENCE)
        self.assertIn(EvidenceType.FK_STRUCTURAL, STRONG_EVIDENCE)
        self.assertNotIn(EvidenceType.DISTRIBUTION, STRONG_EVIDENCE)

    def test_medium_set_contains_expected(self):
        self.assertIn(EvidenceType.DISTRIBUTION, MEDIUM_EVIDENCE)
        self.assertIn(EvidenceType.EMBEDDING, MEDIUM_EVIDENCE)
        self.assertNotIn(EvidenceType.IDENTIFIER, MEDIUM_EVIDENCE)


class TestSemanticTieBreaker(unittest.TestCase):
    """LLM tie-breaker rule (v0.5.1).

    The local 1.7B reasoner can nudge an under-supported pair to MATCH
    when (a) it votes MATCH with confidence ≥ 0.8 and (b) the algorithm
    has corroborated with at least one medium. Without an algorithmic
    corroboration the LLM votes alone and is ignored — the model is
    too noisy for solo promotion.
    """

    def setUp(self) -> None:
        from silos_mesh.core import VERDICT_MATCH, VERDICT_NO
        self.left = ColumnRef(silo="A", asset="t1", column="c")
        self.right = ColumnRef(silo="B", asset="t2", column="d")
        self.VERDICT_MATCH = VERDICT_MATCH
        self.VERDICT_NO = VERDICT_NO

    def _sem(self, verdict: str, conf: float) -> Evidence:
        return Evidence(
            worker_id="semantic_worker_v1",
            score=conf if verdict == "MATCH" else 1 - conf,
            rationale=f"LLM said {verdict}",
            evidence_type=EvidenceType.SEMANTIC,
            extras={"verdict": verdict, "confidence": conf},
        )

    def test_semantic_match_with_one_medium_promotes_to_match(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.DISTRIBUTION), self._sem(self.VERDICT_MATCH, 0.85)),
        )
        self.assertEqual(p.promotion, "MATCH")

    def test_semantic_match_below_threshold_does_not_promote(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.DISTRIBUTION), self._sem(self.VERDICT_MATCH, 0.6)),
        )
        # Conf < 0.8 → tie-breaker ignored → falls back to NO.
        self.assertEqual(p.promotion, "NO")

    def test_semantic_match_alone_does_not_promote(self):
        """The LLM voting alone (no algorithmic corroboration) is ignored."""
        p = CandidatePair(
            self.left, self.right,
            (self._sem(self.VERDICT_MATCH, 0.95),),
        )
        self.assertEqual(p.promotion, "NO")

    def test_semantic_match_alongside_strong_still_match(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.IDENTIFIER), self._sem(self.VERDICT_MATCH, 0.7)),
        )
        # Strong already promotes; LLM is informational only.
        self.assertEqual(p.promotion, "MATCH")

    def test_semantic_no_with_one_medium_demotes_to_no(self):
        """LLM NO + single algorithmic medium → demote to NO."""
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.DISTRIBUTION), self._sem(self.VERDICT_NO, 0.9)),
        )
        self.assertEqual(p.promotion, "NO")

    def test_semantic_no_does_not_demote_a_strong_match(self):
        """LLM NO contradicts STRONG but algorithm wins (auditor-visible)."""
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.IDENTIFIER), self._sem(self.VERDICT_NO, 0.95)),
        )
        self.assertEqual(p.promotion, "MATCH")

    def test_two_mediums_promote_even_without_llm(self):
        """Existing rule unaffected when the LLM doesn't vote."""
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.DISTRIBUTION), _ev(EvidenceType.PATTERN)),
        )
        self.assertEqual(p.promotion, "CANDIDATE_LIKELY")


class TestValueOverlapVeto(unittest.TestCase):
    """v0.6.0 — negative evidence blocks shape-only promotion.

    This is the fix for the observed false-positive pattern where two
    categorical columns (``hospitales.Tipo`` vs ``hospitales.Nombre``)
    reached CANDIDATE_LIKELY purely because DISTRIBUTION + PATTERN
    said their *shape* matched.
    """

    def setUp(self) -> None:
        self.left = ColumnRef(silo="A", asset="t1", column="tipo")
        self.right = ColumnRef(silo="A", asset="t2", column="nombre")

    def _disjoint(self) -> Evidence:
        return Evidence(
            worker_id="value_overlap_worker_v1",
            score=1.0,
            rationale="disjoint categorical sets",
            evidence_type=EvidenceType.VALUE_DISJOINT,
            extras={"jaccard": 0.0, "left_cardinality": 4,
                    "right_cardinality": 6},
        )

    def _overlap(self) -> Evidence:
        return Evidence(
            worker_id="value_overlap_worker_v1",
            score=0.8,
            rationale="shares real values",
            evidence_type=EvidenceType.VALUE_OVERLAP,
            extras={"jaccard": 0.8, "shared_count": 40, "union_count": 50},
        )

    def test_veto_blocks_two_medium_promotion(self):
        """The exact false-positive case we are fixing."""
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.DISTRIBUTION), _ev(EvidenceType.PATTERN),
             self._disjoint()),
        )
        self.assertEqual(p.promotion, "NO")
        self.assertTrue(p._vetoed)

    def test_veto_blocks_single_medium_and_semantic(self):
        """The LLM cannot override a value-level veto."""
        sem = Evidence(
            worker_id="semantic_worker_v1", score=0.95,
            rationale="model says match", evidence_type=EvidenceType.SEMANTIC,
            extras={"verdict": "MATCH", "confidence": 0.95},
        )
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.DISTRIBUTION), self._disjoint(), sem),
        )
        self.assertEqual(p.promotion, "NO")

    def test_veto_blocks_strong_match(self):
        """Even identifier shape evidence cannot survive a veto."""
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.IDENTIFIER), self._disjoint()),
        )
        self.assertEqual(p.promotion, "NO")

    def test_value_overlap_alone_promotes_to_match(self):
        """The positive path: real shared values are strong evidence."""
        p = CandidatePair(self.left, self.right, (self._overlap(),))
        self.assertEqual(p.promotion, "MATCH")

    def test_exclusion_still_wins_over_overlap(self):
        """Compliance guards keep absolute precedence."""
        p = CandidatePair(
            self.left, self.right,
            (self._overlap(), _ev(EvidenceType.EXCLUSION)),
        )
        self.assertEqual(p.promotion, "EXCLUDED")

    def test_special_still_wins_over_overlap(self):
        p = CandidatePair(
            self.left, self.right,
            (self._overlap(), _ev(EvidenceType.SPECIAL)),
        )
        self.assertEqual(p.promotion, "REDUCED")

    def test_no_veto_leaves_algorithmic_rules_untouched(self):
        p = CandidatePair(
            self.left, self.right,
            (_ev(EvidenceType.DISTRIBUTION), _ev(EvidenceType.PATTERN)),
        )
        self.assertFalse(p._vetoed)
        self.assertEqual(p.promotion, "CANDIDATE_LIKELY")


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
        self.assertEqual(again.promotion, p.promotion)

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
            sample_values=("a@b.com", "c@d.com"),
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