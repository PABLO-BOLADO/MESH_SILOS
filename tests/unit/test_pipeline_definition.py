"""The worker pipeline must have exactly one definition.

v0.7.3. ``DEFAULT_WORKERS`` was spelled out twice: eight entries in
``silos_mesh.matching.orchestrator`` and two in
``silos_mesh.matching.workers``. Anything importing the latter silently ran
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
        from silos_mesh.matching.orchestrator import DEFAULT_WORKERS as from_orch
        from silos_mesh.matching.workers import DEFAULT_WORKERS as from_workers
        from silos_mesh.matching.workers.pipeline import (
            DEFAULT_WORKERS as from_pipeline,
        )

        self.assertIs(from_pipeline, from_orch)
        self.assertIs(from_pipeline, from_workers,
                      "the pipeline is defined in more than one place; "
                      "the import path decides which workers run")

    def test_pipeline_has_the_expected_workers(self):
        from silos_mesh.matching.workers.pipeline import DEFAULT_WORKERS
        names = [w.__name__ for w in DEFAULT_WORKERS]
        for required in ("IdentifierWorker", "ValueOverlapWorker",
                         "FrameworkWorker",
                         "DistributionWorker", "TemporalWorker",
                         "LateralWorker", "StructuralWorker",
                         "SemanticWorker"):
            self.assertIn(required, names)
        # v0.8.36: EmbeddingWorker is deliberately NOT in the default set.
        # It hashes strings with sha256 -- no embedding model ships, and
        # none can be installed without leaving the air gap -- and on a real
        # weave it returned cosine exactly 1.000 for 22 of 24 pairs, all of
        # which held identical value sets. That is ValueOverlapWorker's job
        # computed worse, at 84% of the run time. Removing it: 0.574 s ->
        # 0.203 s, zero verdict changes.
        #
        # If you wire a real model into `_embed_backend()`, put it back and
        # delete this assertion.
        self.assertNotIn(
            "EmbeddingWorker",
            names,
            msg=(
                "EmbeddingWorker is inert without a real model; listing it "
                "makes the worker table claim a signal that is not produced"
            ),
        )
        self.assertEqual(
            len(names), len(set(names)),
            f"a worker is listed twice: {names}",
        )

    def test_value_overlap_is_in_the_default_pipeline(self):
        """The worker that verifies real values must not be opt-in."""
        from silos_mesh.matching.workers.pipeline import DEFAULT_WORKERS
        self.assertIn("ValueOverlapWorker",
                      [w.__name__ for w in DEFAULT_WORKERS])


if __name__ == "__main__":
    unittest.main()