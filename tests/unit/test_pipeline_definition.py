"""The worker pipeline must have exactly one definition.

v0.7.3. ``DEFAULT_WORKERS`` was spelled out twice: eight entries in
``mesh_silos.matching.orchestrator`` and two in
``mesh_silos.matching.workers``. Anything importing the latter silently ran
a pipeline with no distribution, temporal, lateral, structural,
embedding or semantic worker — a materially different product
depending on the import path, and invisible to the test suite because
both variants were self-consistent.

This pins the identity, not just the contents: the three import paths
must resolve to the *same object*, so a future redefinition cannot
quietly split them again.
"""

from __future__ import annotations

import unittest


class TestSinglePipelineDefinition(unittest.TestCase):

    def test_all_import_paths_resolve_to_one_object(self):
        from mesh_silos.matching.orchestrator import DEFAULT_WORKERS as from_orch
        from mesh_silos.matching.workers import DEFAULT_WORKERS as from_workers
        from mesh_silos.matching.workers.pipeline import (
            DEFAULT_WORKERS as from_pipeline,
        )

        self.assertIs(from_pipeline, from_orch)
        self.assertIs(from_pipeline, from_workers,
                      "the pipeline is defined in more than one place; "
                      "the import path decides which workers run")

    def test_pipeline_has_the_expected_workers(self):
        from mesh_silos.matching.workers.pipeline import DEFAULT_WORKERS
        names = [w.__name__ for w in DEFAULT_WORKERS]
        for required in ("IdentifierWorker", "ValueOverlapWorker",
                         "FrameworkWorker",
                         "DistributionWorker", "TemporalWorker",
                         "LateralWorker", "StructuralWorker",
                         "SemanticWorker"):
            self.assertIn(required, names)
        # EmbeddingWorker is deliberately NOT in the default set. Its old
        # content hashed strings with sha256 and called the result semantic
        # similarity -- on a real weave cosine was exactly 1.000 for 22 of 24
        # pairs, all of which held identical value sets. That is
        # ValueOverlapWorker's job computed worse, at 84% of the run time.
        # Removing it: 0.574 s -> 0.203 s, zero verdict changes.
        #
        # v0.8.65 deleted that implementation and replaced it with a worker
        # that consumes vectors from a caller-installed backend. It still does
        # not go in this tuple, for a different reason: with a backend it scores
        # *every* pair, and spending model time on all of them is the
        # operator's choice, not a default. Wire it as
        # `DEFAULT_WORKERS + (EmbeddingWorker,)` and delete this assertion.
        self.assertNotIn(
            "EmbeddingWorker",
            names,
            msg=(
                "EmbeddingWorker is opt-in: it is inert without a backend and "
                "expensive with one. Listing it here would make the worker "
                "table claim a signal the default run does not produce."
            ),
        )
        self.assertEqual(
            len(names), len(set(names)),
            f"a worker is listed twice: {names}",
        )

    def test_value_overlap_is_in_the_default_pipeline(self):
        """The worker that verifies real values must not be opt-in."""
        from mesh_silos.matching.workers.pipeline import DEFAULT_WORKERS
        self.assertIn("ValueOverlapWorker",
                      [w.__name__ for w in DEFAULT_WORKERS])


if __name__ == "__main__":
    unittest.main()