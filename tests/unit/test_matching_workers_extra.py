"""Extra coverage for the matching workers — structural, temporal, embedding."""

from __future__ import annotations

import unittest

from mesh_silos.connectors.base import SiloAsset
from mesh_silos.core import CType, DistSignature, PII
from mesh_silos.matching.workers.base import ColumnMeta
from mesh_silos.matching.workers.distribution_worker import DistributionWorker
from mesh_silos.matching.workers.embedding_worker import EmbeddingWorker
from mesh_silos.matching.workers.structural_worker import (
    _BLOOM_K, _BLOOM_M, _bloom_for, _overlap, StructuralWorker,
)
from mesh_silos.matching.workers.temporal_worker import TemporalWorker


def _sig(ctype: CType, pii: PII = PII.NONE, samples: tuple = ()) -> DistSignature:
    return DistSignature(
        n=100, n_null=0, n_uniq_estimate=95, lang=None,
        pii=pii, ctype=ctype, sample_values=samples,
    )


def _meta(silo: str, asset: str, col: str, ctype: CType, samples: tuple = ()) -> ColumnMeta:
    return ColumnMeta(
        asset=SiloAsset(silo=silo, name=asset, kind="table", columns=(col,),
                         location="mem", row_count=100),
        column=col, header=col, signature=_sig(ctype, samples=samples),
    )


class TestDistribution(unittest.TestCase):

    def test_emits_for_similar_names(self):
        w = DistributionWorker()
        a = _meta("a", "t", "branch_name", CType.NAME,
                  samples=("Madrid Centro", "Madrid Norte", "Madrid Sur", "Barcelona Eixample"))
        b = _meta("b", "t", "nombre", CType.NAME,
                  samples=("Madrid Centro", "Madrid Norte", "Madrid Sur", "Barcelona Eixample"))
        evs = list(w.evidence(a, b))
        self.assertTrue(any(e.evidence_type.value == "DISTRIBUTION" for e in evs))

    def test_candidates_skip_strong_identifiers(self):
        """Identifier CTYPES (email, phone, IBAN, ...) are filtered out at the
        ``candidates()`` level — they're the IdentifierWorker's job.
        ``evidence()`` itself is a pure shape comparator and can emit on
        any two columns with matching distributions, regardless of ctype.
        """
        w = DistributionWorker()
        a = _meta("a", "t", "x", CType.EMAIL, samples=("a@b.com", "c@d.com"))
        b = _meta("b", "t", "y", CType.PHONE_E164, samples=("+34666789101", "+34611002123"))
        metas = [a, b]
        cands = list(w.candidates(metas))
        self.assertEqual(cands, [])


class TestTemporal(unittest.TestCase):

    def test_emits_for_overlapping_dates(self):
        w = TemporalWorker()
        a = _meta("a", "t", "open_date", CType.DATE,
                  samples=("2024-01-15", "2024-02-20", "2024-03-25", "2024-04-10"))
        b = _meta("b", "t", "open_dt", CType.DATETIME,
                  samples=("2024-01-15T09:30:00", "2024-02-20T11:00:00",
                           "2024-03-25T14:30:00", "2024-04-10T16:00:00"))
        evs = list(w.evidence(a, b))
        self.assertTrue(any(e.evidence_type.value == "TEMPORAL" for e in evs))

    def test_no_evidence_for_non_dates(self):
        w = TemporalWorker()
        a = _meta("a", "t", "amount", CType.AMOUNT, samples=("1.50", "2.75"))
        b = _meta("b", "t", "amount_eur", CType.AMOUNT, samples=("3.10", "4.25"))
        evs = list(w.evidence(a, b))
        self.assertEqual(evs, [])


class TestEmbedding(unittest.TestCase):

    def setUp(self):
        # Explicit, because the backend is process-wide state: this test is
        # about the *uninstalled* case and must not depend on what another
        # module left behind.
        from mesh_silos.embeddings import get_backend, set_backend

        self._previous = get_backend()
        set_backend(None)

    def tearDown(self):
        from mesh_silos.embeddings import set_backend

        set_backend(self._previous)

    def test_emits_nothing_even_on_an_exact_value_match(self):
        """Inert while no backend is installed, v0.8.65.

        This asserted the opposite for years, and it was the clearest
        evidence that the worker was not doing what its name said: a
        sha256 fold returned cosine exactly 1.000 for two columns holding
        the *same strings*, which is `ValueOverlapWorker`'s job done
        badly. Measured on a real weave, 22 of 24 emitting pairs had
        literally identical sampled value sets.

        So the honest test is the one below: with nothing installed the
        worker emits nothing, even when the inputs would have made the
        old one emit.
        """
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.FREE_TEXT,
                  samples=("hello world", "good morning", "great day"))
        b = _meta("b", "t", "y", CType.FREE_TEXT,
                  samples=("hello world", "good morning", "great day"))
        evs = list(w.evidence(a, b))
        self.assertFalse(
            any(e.evidence_type.value == "EMBEDDING" for e in evs),
            msg=(
                "EmbeddingWorker must emit nothing while no backend is "
                "installed. If this failed, something installed one globally "
                "and did not uninstall it — see mesh_silos.embeddings."
                "set_backend. The reachable path is covered in "
                "tests/unit/test_embedding_worker.py::TestReachableWithABackend."
            ),
        )

    def test_no_evidence_when_empty(self):
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.UNKNOWN)
        b = _meta("b", "t", "y", CType.UNKNOWN)
        evs = list(w.evidence(a, b))
        self.assertEqual(evs, [])


class TestStructuralBloom(unittest.TestCase):

    def test_bloom_and_overlap(self):
        # Same values in both → high overlap.
        s1 = _bloom_for(["a@b.com", "c@d.com", "e@f.com"])
        s2 = _bloom_for(["a@b.com", "c@d.com", "e@f.com"])
        ov = _overlap(s1, s2)
        self.assertGreater(ov, 0.5)

        # Different values → low overlap.
        s3 = _bloom_for(["x@y.com", "z@w.com", "m@n.com"])
        ov_low = _overlap(s1, s3)
        self.assertLess(ov_low, 0.5)

    def test_structural_worker_with_bloom(self):
        w = StructuralWorker()
        a = _meta("a", "t", "iban", CType.IBAN)
        a.extras["bloom"] = _bloom_for(["ES7600000000000000000001", "ES7600000000000000000002"])
        b = _meta("b", "t", "iban", CType.IBAN)
        b.extras["bloom"] = _bloom_for(["ES7600000000000000000001", "ES7600000000000000000002"])
        evs = list(w.evidence(a, b))
        self.assertTrue(any(e.evidence_type.value == "FK_STRUCTURAL" for e in evs))

    def test_structural_worker_no_bloom(self):
        w = StructuralWorker()
        a = _meta("a", "t", "iban", CType.IBAN)
        b = _meta("b", "t", "iban", CType.IBAN)
        evs = list(w.evidence(a, b))
        self.assertEqual(evs, [])


class TestLateral(unittest.TestCase):

    def test_emits_nothing_for_unrelated_types(self):
        """The always-yes regression.

        This used to assert ``PATTERN`` was emitted for an IBAN pair —
        the worker emitted it for *every* pair at ``score=0.0`` (595 of
        595 on a real run), which made the medium-evidence gate
        meaningless. It now emits only when the two columns actually
        share a shape signal. See ``test_lateral_gating.py``.
        """
        from mesh_silos.matching.workers.lateral_worker import LateralWorker
        w = LateralWorker()
        a = _meta("a", "t", "iban", CType.IBAN)
        b = _meta("b", "t", "prima_anual_eur", CType.AMOUNT)
        self.assertEqual(list(w.evidence(a, b)), [])


class TestDistributionCandidates(unittest.TestCase):

    def test_candidate_filtering(self):
        w = DistributionWorker()
        metas = [
            _meta("a", "t", "email", CType.EMAIL),
            _meta("a", "t", "name", CType.NAME),
            _meta("b", "t", "name", CType.NAME),
            _meta("b", "t", "iban", CType.IBAN),
        ]
        candidates = list(w.candidates(metas))
        # Should suggest name↔name only (IBAN and EMAIL are skipped).
        self.assertEqual(candidates, [(1, 2)])


if __name__ == "__main__":
    unittest.main()