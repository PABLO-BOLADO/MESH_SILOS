"""``SemanticWorker.candidates`` must not materialise the pair space.

It used to ``return [(i, j) for i, j in combinations(range(len(metas)), 2)]``
— a list of *every* pair — justified by a docstring sentence ("so the
orchestrator can ``list`` it once and reuse it") that describes the
orchestrator as it was before it was changed to consume candidates in bounded
batches. At 24 000 columns that list is 287 830 001 tuples, allocated before
the coordinator gets a chance to bound anything.

``EmbeddingWorker`` and ``IdentifierWorker`` already yield. This asserts the
third one does too, so the property is pinned rather than remembered — and
pins the emission order, which is the only thing the list form bought.
"""

from __future__ import annotations

import unittest
from collections.abc import Iterator

from mesh_silos.connectors.base import SiloAsset
from mesh_silos.core import CType, DistSignature, PII
from mesh_silos.matching.workers.base import ColumnMeta
from mesh_silos.matching.workers.semantic_worker import SemanticWorker


def _metas(n: int) -> list[ColumnMeta]:
    asset = SiloAsset(silo="s", name="t", kind="table", columns=tuple(f"c{i}" for i in range(n)))
    return [
        ColumnMeta(
            asset=asset,
            column=f"c{i}",
            header=f"c{i}",
            signature=DistSignature(
                n=1, n_null=0, n_uniq_estimate=1, lang=None, pii=PII.NONE, ctype=CType.UNKNOWN
            ),
        )
        for i in range(n)
    ]


#: ``SemanticWorker(reasoner=<object>)`` is the documented programmatic
#: opt-in, so this exercises the *enabled* path without a model, a GGUF or
#: any environment variable.
def _enabled() -> SemanticWorker:
    return SemanticWorker(reasoner=object())  # type: ignore[arg-type]


class TestSemanticWorkerCandidatesAreLazy(unittest.TestCase):

    def test_candidates_is_not_a_materialised_sequence(self):
        worker = _enabled()
        candidates = worker.candidates(_metas(200))
        self.assertNotIsInstance(
            candidates, (list, tuple),
            msg="candidates() materialised the whole pair space; it must yield, "
                "like EmbeddingWorker and IdentifierWorker",
        )
        self.assertIsInstance(candidates, Iterator)

    def test_consuming_one_pair_does_not_build_the_whole_list(self):
        """The point of laziness: a 20 000-column set is ~2e8 pairs.

        Materialising them takes seconds and gigabytes; taking the first
        pair must not. The assertion is on the shape, not on a timing, so
        it cannot flake on a slow machine.
        """
        worker = _enabled()
        candidates = worker.candidates(_metas(20_000))
        first = next(iter(candidates))
        self.assertEqual(first, (0, 1))
        self.assertNotIsInstance(candidates, (list, tuple))

    def test_emission_order_is_the_combinations_order(self):
        """The only property the list form provided, kept."""
        worker = _enabled()
        first_three = [p for _i, p in zip(range(3), worker.candidates(_metas(4)))]
        self.assertEqual(first_three, [(0, 1), (0, 2), (0, 3)])

    def test_a_disabled_worker_emits_no_candidates(self):
        """Off still means "no opinion", and still means no work queued."""
        worker = SemanticWorker(enabled=False)
        self.assertEqual(list(worker.candidates(_metas(50))), [])

    def test_candidates_are_compatible_with_the_orchestrator_loop(self):
        """The only product caller iterates without ``list()``."""
        worker = _enabled()
        seen = 0
        for _ in worker.candidates(_metas(50)):
            seen += 1
        self.assertEqual(seen, 50 * 49 // 2)


if __name__ == "__main__":
    unittest.main()
