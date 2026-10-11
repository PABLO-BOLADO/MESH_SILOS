"""EmbeddingWorker is inert by default — and must stay that way until a
real embedding model exists.

These tests exist to pin the *honest* contract, not the old behaviour.
The worker used to emit 24 records with cosine 1.000 and a rationale
promising "BGE-M3 ships in 0.2"; 22 of those 24 were pairs whose value
sets were literally identical, i.e. duplicates of VALUE_OVERLAP. See
``silos_mesh/matching/workers/embedding_worker.py`` for the measurement.

If you are here to re-enable the worker, first read that module.
"""

from __future__ import annotations

import unittest

from silos_mesh.connectors.base import SiloAsset
from silos_mesh.core import PII, CType, DistSignature
from silos_mesh.matching.workers.base import ColumnMeta
from silos_mesh.matching.workers.embedding_worker import (
    EmbeddingWorker,
    _embed_backend,
    _hash_embed,
)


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


_TWO_TEXT = ("hello world", "good morning", "great day", "fine evening")


class TestEmbeddingIsInert(unittest.TestCase):
    """The default worker must emit nothing and score nothing."""

    def test_default_is_disabled(self):
        self.assertFalse(EmbeddingWorker().enabled)

    def test_no_embedding_backend_is_installed(self):
        # The whole suppression argument rests on this: a hash is all
        # that has ever run here, because no model exists to run.
        self.assertFalse(_embed_backend())

    def test_candidates_are_empty(self):
        metas = [
            _meta("a", "t", "x", CType.FREE_TEXT, _TWO_TEXT),
            _meta("b", "t", "y", CType.FREE_TEXT, _TWO_TEXT),
        ]
        self.assertEqual(list(EmbeddingWorker().candidates(metas)), [])

    def test_no_evidence_for_identical_samples(self):
        # The exact case the old test asserted the opposite of: two
        # columns with identical values scored cosine 1.000.
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.FREE_TEXT, _TWO_TEXT)
        b = _meta("b", "t", "y", CType.FREE_TEXT, _TWO_TEXT)
        self.assertEqual(list(w.evidence(a, b)), [])

    def test_no_evidence_for_dissimilar_samples(self):
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.FREE_TEXT, ("alpha", "beta", "gamma"))
        b = _meta("b", "t", "y", CType.FREE_TEXT, ("delta", "epsilon", "zeta"))
        self.assertEqual(list(w.evidence(a, b)), [])

    def test_no_evidence_for_empty_samples(self):
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.UNKNOWN)
        b = _meta("b", "t", "y", CType.UNKNOWN)
        self.assertEqual(list(w.evidence(a, b)), [])


class TestNoFalseModelClaim(unittest.TestCase):
    """Guard the credibility defect itself: no shipped text may promise
    a model that does not exist."""

    def test_module_docstring_does_not_promise_a_model(self):
        from silos_mesh.matching.workers import embedding_worker as mod

        doc = (mod.__doc__ or "").lower()
        self.assertNotIn("ships in 0.2", doc)

    def test_no_emitted_rationale_names_a_model(self):
        # Force the scoring path open by faking the backend, then check
        # the rationale names the real producer rather than a model.
        import silos_mesh.matching.workers.embedding_worker as mod

        original = mod._embed_backend
        mod._embed_backend = lambda: True
        try:
            w = mod.EmbeddingWorker(enabled=True)
            self.assertTrue(w.enabled)
            a = _meta("a", "t", "x", CType.FREE_TEXT, _TWO_TEXT)
            b = _meta("b", "t", "y", CType.FREE_TEXT, _TWO_TEXT)
            evs = list(w.evidence(a, b))
        finally:
            mod._embed_backend = original

        self.assertEqual(len(evs), 1)
        rationale = evs[0].rationale.lower()
        self.assertNotIn("bge-m3 ships", rationale)
        self.assertNotIn("ships in 0.2", rationale)
        self.assertIn("not semantic similarity", rationale)
        # And it must say what actually produced the number.
        self.assertIn("sha-256", rationale)
        self.assertEqual(evs[0].extras["model"], "none")
        self.assertIs(evs[0].extras["semantic"], False)


class TestHashEmbedIsAFingerprint(unittest.TestCase):
    """The helper stays, so the measurement can be reproduced — but its
    documented meaning is 'string identity', never 'meaning'."""

    def test_identical_strings_give_cosine_one(self):
        a = _hash_embed("Madrid Centro")
        b = _hash_embed("Madrid Centro")
        self.assertAlmostEqual(sum(x * y for x, y in zip(a, b)), 1.0, places=9)

    def test_different_strings_give_low_cosine(self):
        a = _hash_embed("Madrid Centro")
        b = _hash_embed("Warsaw Centrum")
        cos = sum(x * y for x, y in zip(a, b))
        self.assertLess(cos, 0.5)

    def test_empty_string_is_zero_vector(self):
        self.assertEqual(set(_hash_embed("")), {0.0})

    def test_enabled_requires_a_real_backend(self):
        # enabled=True alone must not resurrect the hash path.
        self.assertFalse(EmbeddingWorker(enabled=True).enabled)


if __name__ == "__main__":
    unittest.main()