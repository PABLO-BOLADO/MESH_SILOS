"""EmbeddingWorker: inert without a backend, real with one.

These tests pin **both halves** of the contract, and the second half is the
point. Until v0.8.65 this module only tested the inert side, because the worker
gated on ``_embed_backend()`` returning a hard-coded ``False`` — so
``EvidenceType.EMBEDDING`` was declared, grouped into ``MEDIUM_EVIDENCE``, and
unreachable by construction. A suite that only proves "it emits nothing" passes
on that defect forever, which is how it survived from 0.2 to 0.8.65.

So:

* with no backend, the worker proposes no candidates and emits nothing;
* with one installed, it proposes every pair, emits ``EMBEDDING``, and names the
  backend and model that produced the score.

If the second half is ever deleted, ``EvidenceType.EMBEDDING`` has to go with it
(see the note in ``mesh_silos/core.py``): the type is only honest while
something can emit it.

The old tests here also covered ``_hash_embed``, the SHA-256 fingerprint that was
sold as semantic similarity. That helper is deleted, and
``TestTheFakeBackendIsGone`` asserts it stays deleted — a plausible-looking
implementation behind a disabled flag is one edit away from being believed.
"""

from __future__ import annotations

import unittest

from mesh_silos.connectors.base import SiloAsset
from mesh_silos.core import (
    MEDIUM_EVIDENCE,
    PII,
    CandidatePair,
    ColumnRef,
    CType,
    DistSignature,
    Evidence,
    EvidenceType,
)
from mesh_silos.embeddings import get_backend, set_backend
from mesh_silos.matching.workers.base import ColumnMeta
from mesh_silos.matching.workers.embedding_worker import EmbeddingWorker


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


class _BagOfWordsBackend:
    """A deterministic stand-in for a real embedder.

    Deliberately *not* something that impersonates a model: it is a bag-of-words
    count over a fixed vocabulary, it says so in ``name``, and the assertions
    read that name back. What these tests establish is the plumbing — vectors
    in, cosine out, attributable record — not embedding quality, which nothing
    here can claim.
    """

    name = "test-bow"
    model = "unit-fixture-v1"

    _VOCAB = ("hello", "world", "good", "morning", "great", "day", "fine", "evening",
              "delta", "epsilon", "zeta")

    def embed(self, texts):
        return [tuple(float(t.lower().count(w)) for w in self._VOCAB) for t in texts]


class _NoBackendInstalled(unittest.TestCase):
    """Guarantees the process default is inert for the tests that need it.

    A backend is module-level state, so a test that installs one must undo it.
    Every class below that touches the seam restores it, which is what makes
    these tests order-independent.
    """

    def setUp(self):
        self._previous = get_backend()
        set_backend(None)

    def tearDown(self):
        set_backend(self._previous)


class TestEmbeddingIsInert(_NoBackendInstalled):
    """The default worker must emit nothing and score nothing."""

    def test_default_is_disabled(self):
        self.assertFalse(EmbeddingWorker().enabled)

    def test_no_embedding_backend_is_installed(self):
        # The whole inert argument rests on this: nothing ships a backend
        # and no extra installs one.
        self.assertIsNone(get_backend())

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

    def test_enabled_is_read_live_not_captured(self):
        # A launcher may install the backend after the pipeline is built, so a
        # cached answer would make behaviour depend on wiring order.
        w = EmbeddingWorker()
        self.assertFalse(w.enabled)
        set_backend(_BagOfWordsBackend())
        self.assertTrue(w.enabled)


class TestReachableWithABackend(unittest.TestCase):
    """``EvidenceType.EMBEDDING`` must be emitted by something, or it goes."""

    def setUp(self):
        self._previous = get_backend()
        set_backend(_BagOfWordsBackend())

    def tearDown(self):
        set_backend(self._previous)

    def test_the_type_is_declared_medium(self):
        # Read together with the reachability assertions below: a declared type
        # is only allowed to sit in this set while an emitter exists.
        self.assertIn(EvidenceType.EMBEDDING, MEDIUM_EVIDENCE)

    def test_a_record_from_this_worker_moves_the_verdict(self):
        """Why reachability matters, rather than being a tidiness point.

        ``CandidatePair.promotion`` returns ``CANDIDATE_LIKELY`` at
        ``medium_count >= 2``, and ``medium_count`` counts records whose type is
        in ``MEDIUM_EVIDENCE``. So an ``EMBEDDING`` record is a promotion input:
        while the type was declared but unreachable it was a promotion input
        that could never be present, which is the defect v0.8.65 fixed. This
        test pins the consequence so the declaration cannot be judged
        decorative.
        """
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.FREE_TEXT, ("hello world", "good morning"))
        b = _meta("b", "t", "y", CType.FREE_TEXT, ("hello world", "good morning"))
        evidences = list(w.evidence(a, b))
        self.assertEqual(len(evidences), 1)

        left = ColumnRef(silo="a", asset="t", column="x")
        right = ColumnRef(silo="b", asset="t", column="y")
        embed_only = CandidatePair(left, right, tuple(evidences))
        self.assertEqual(embed_only.medium_count, 1)
        self.assertEqual(embed_only.promotion, "NO")

        with_one_more = CandidatePair(
            left, right,
            tuple(evidences) + (Evidence(
                worker_id="unit", score=0.9, rationale="unit-test",
                evidence_type=EvidenceType.DISTRIBUTION,
            ),),
        )
        self.assertEqual(with_one_more.medium_count, 2)
        self.assertEqual(with_one_more.promotion, "CANDIDATE_LIKELY")

    def test_enabled_true(self):
        self.assertTrue(EmbeddingWorker().enabled)

    def test_candidates_are_every_pair(self):
        metas = [_meta("s", "t", f"c{i}", CType.FREE_TEXT, _TWO_TEXT) for i in range(3)]
        self.assertEqual(
            list(EmbeddingWorker().candidates(metas)), [(0, 1), (0, 2), (1, 2)]
        )

    def test_emits_embedding_on_overlapping_samples(self):
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.FREE_TEXT, ("hello world", "good morning"))
        b = _meta("b", "t", "y", CType.FREE_TEXT, ("good morning", "hello world"))
        evs = list(w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        ev = evs[0]
        self.assertEqual(ev.evidence_type, EvidenceType.EMBEDDING)
        self.assertAlmostEqual(ev.score, 1.0, places=9)
        self.assertEqual(ev.worker_id, "embedding_worker_v1")
        # The number must be attributable to named weights.
        self.assertEqual(ev.extras["backend"], "test-bow")
        self.assertEqual(ev.extras["model"], "unit-fixture-v1")
        self.assertIn("test-bow", ev.rationale)

    def test_emits_nothing_below_threshold(self):
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.FREE_TEXT, ("hello world",))
        b = _meta("b", "t", "y", CType.FREE_TEXT, ("delta epsilon zeta",))
        self.assertEqual(list(w.evidence(a, b)), [])

    def test_no_vector_for_an_empty_column_means_no_record(self):
        # A zero vector against a real one scores 0.0, which would read as a
        # considered negative verdict rather than an absence of input.
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.FREE_TEXT, ("hello world",))
        b = _meta("b", "t", "y", CType.FREE_TEXT, ())
        self.assertEqual(list(w.evidence(a, b)), [])

    def test_samples_are_bounded(self):
        seen: list[int] = []

        class _Counting:
            name = "test-counting"
            model = "unit-fixture-v1"

            def embed(self, texts):
                seen.append(len(texts))
                return [tuple([1.0, 0.0]) for _ in texts]

        set_backend(_Counting())
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.FREE_TEXT, tuple(f"hello {i}" for i in range(200)))
        b = _meta("b", "t", "y", CType.FREE_TEXT, tuple(f"hello {i}" for i in range(200)))
        list(w.evidence(a, b))
        self.assertEqual(seen, [32, 32])

    def test_a_width_change_between_columns_is_refused(self):
        # Zipping a 2-wide vector against a 4-wide one would silently drop
        # dimensions and report a similarity over an arbitrary prefix.
        class _Widening:
            name = "test-widening"
            model = "unit-fixture-v1"

            def embed(self, texts):
                return [tuple([1.0] * (2 if "hello" in t else 4)) for t in texts]

        set_backend(_Widening())
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.FREE_TEXT, ("hello world",))
        b = _meta("b", "t", "y", CType.FREE_TEXT, ("delta epsilon",))
        with self.assertRaises(ValueError) as ctx:
            list(w.evidence(a, b))
        self.assertIn("dimensions", str(ctx.exception))

    def test_a_width_change_within_one_call_is_refused(self):
        class _Ragged:
            name = "test-ragged"
            model = "unit-fixture-v1"

            def embed(self, texts):
                return [tuple([1.0] * (2 if i else 3)) for i, _ in enumerate(texts)]

        set_backend(_Ragged())
        w = EmbeddingWorker()
        a = _meta("a", "t", "x", CType.FREE_TEXT, ("hello", "world"))
        b = _meta("b", "t", "y", CType.FREE_TEXT, ("hello", "world"))
        with self.assertRaises(ValueError) as ctx:
            list(w.evidence(a, b))
        self.assertIn("differing width", str(ctx.exception))


class TestBackendInstallationContract(unittest.TestCase):
    """An unattributable backend is refused at installation, not mid-weave."""

    def setUp(self):
        self._previous = get_backend()

    def tearDown(self):
        set_backend(self._previous)

    def test_an_anonymous_backend_is_refused(self):
        class _Anon:
            model = "unit-fixture-v1"

            def embed(self, texts):
                return [tuple([1.0]) for _ in texts]

        with self.assertRaises(ValueError) as ctx:
            set_backend(_Anon())
        self.assertIn("name", str(ctx.exception))

    def test_a_backend_without_a_model_is_refused(self):
        class _NoModel:
            name = "test-nomodel"

            def embed(self, texts):
                return [tuple([1.0]) for _ in texts]

        with self.assertRaises(ValueError) as ctx:
            set_backend(_NoModel())
        self.assertIn("model", str(ctx.exception))

    def test_a_backend_without_embed_is_refused(self):
        class _NoEmbed:
            name = "test-noembed"
            model = "unit-fixture-v1"

        with self.assertRaises(ValueError) as ctx:
            set_backend(_NoEmbed())
        self.assertIn("embed", str(ctx.exception))

    def test_none_uninstalls(self):
        set_backend(_BagOfWordsBackend())
        self.assertIsNotNone(get_backend())
        set_backend(None)
        self.assertIsNone(get_backend())


class TestNoFalseModelClaim(unittest.TestCase):
    """Guard the credibility defect itself: no shipped text may promise a
    capability that is not there."""

    def test_the_hash_embedder_is_deleted(self):
        from mesh_silos.matching.workers import embedding_worker as mod

        self.assertFalse(hasattr(mod, "_hash_embed"))
        self.assertFalse(hasattr(mod, "_embed_backend"))

    def test_the_worker_takes_no_enable_flag(self):
        # `enabled=` was the switch that could not be flipped: it was ANDed
        # with an unconditional False. The gate is now the backend itself.
        with self.assertRaises(TypeError):
            EmbeddingWorker(enabled=True)  # type: ignore[call-arg]

    def test_module_docstring_does_not_promise_a_model(self):
        from mesh_silos.matching.workers import embedding_worker as mod

        doc = (mod.__doc__ or "").lower()
        self.assertNotIn("ships in 0.2", doc)
        self.assertNotIn("scheduled for sprint", doc)

    def test_the_embeddings_package_does_not_promise_sprint_two(self):
        import mesh_silos.embeddings as pkg

        doc = (pkg.__doc__ or "").lower()
        self.assertNotIn("scheduled for sprint 2", doc)
        self.assertIn("set_backend", doc)

    def test_no_emitted_rationale_claims_a_model_it_did_not_use(self):
        previous = get_backend()
        try:
            set_backend(_BagOfWordsBackend())
            a = _meta("a", "t", "x", CType.FREE_TEXT, ("hello world", "good morning"))
            b = _meta("b", "t", "y", CType.FREE_TEXT, ("hello world", "good morning"))
            evs = list(EmbeddingWorker().evidence(a, b))
        finally:
            set_backend(previous)

        self.assertEqual(len(evs), 1)
        rationale = evs[0].rationale.lower()
        self.assertNotIn("bge-m3 ships", rationale)
        self.assertNotIn("ships in 0.2", rationale)
        self.assertNotIn("sha-256", rationale)
        # And it must name what actually produced the number.
        self.assertIn("test-bow", rationale)


if __name__ == "__main__":
    unittest.main()