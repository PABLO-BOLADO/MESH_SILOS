"""The worker pipeline must have exactly one definition.

v0.7.3. ``DEFAULT_WORKERS`` was spelled out twice: eight entries in
``silos.matching.orchestrator`` and two in
``silos.matching.workers``. Anything importing the latter silently ran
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
        from silos.matching.orchestrator import DEFAULT_WORKERS as from_orch
        from silos.matching.workers import DEFAULT_WORKERS as from_workers
        from silos.matching.workers.pipeline import (
            DEFAULT_WORKERS as from_pipeline,
        )

        self.assertIs(from_pipeline, from_orch)
        self.assertIs(from_pipeline, from_workers,
                      "the pipeline is defined in more than one place; "
                      "the import path decides which workers run")

    def test_pipeline_has_the_expected_workers(self):
        from silos.matching.workers.pipeline import DEFAULT_WORKERS
        names = [w.__name__ for w in DEFAULT_WORKERS]
        for required in ("IdentifierWorker", "ValueOverlapWorker",
                         "FrameworkWorker",
                         "DistributionWorker", "TemporalWorker",
                         "LateralWorker", "StructuralWorker",
                         "EmbeddingWorker", "SemanticWorker"):
            self.assertIn(required, names)
        self.assertEqual(
            len(names), len(set(names)),
            f"a worker is listed twice: {names}",
        )

    def test_value_overlap_is_in_the_default_pipeline(self):
        """The worker that verifies real values must not be opt-in."""
        from silos.matching.workers.pipeline import DEFAULT_WORKERS
        self.assertIn("ValueOverlapWorker",
                      [w.__name__ for w in DEFAULT_WORKERS])


if __name__ == "__main__":
    unittest.main()