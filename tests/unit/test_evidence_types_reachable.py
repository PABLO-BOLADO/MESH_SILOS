"""Every strong-evidence type must be reachable.

v0.7.5. ``LATERAL_2HOP`` and ``FRAMEWORK_GUIDED`` sat in
``EvidenceType`` *and* in ``STRONG_EVIDENCE`` — so either would have
promoted a pair on its own — while no worker ever emitted them. A
strong signal that can never fire inflates the promotion table and
tells a reader the tool does something it does not.

This test closes both directions of the mistake: a strong type that
nothing emits, and a type that promises more than it delivers.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from mesh_silos.core import STRONG_EVIDENCE, EvidenceType

WORKER_DIR = Path(__file__).resolve().parents[2] / "mesh_silos" / "matching" / "workers"


def _emitted_types() -> set[str]:
    """Evidence types any worker can actually produce.

    Scanned rather than executed: a worker that only fires on a rare
    fixture would be near-impossible to trigger from here, and a
    declared-but-unreachable type is the failure we care about.
    """
    found: set[str] = set()
    for src in WORKER_DIR.glob("*_worker.py"):
        text = src.read_text(encoding="utf-8")
        import re
        found.update(re.findall(
            r"evidence_type\s*=\s*EvidenceType\.([A-Z_0-9]+)", text))
    return found


class TestStrongEvidenceIsReachable(unittest.TestCase):

    def test_every_strong_type_has_a_worker(self):
        emitted = _emitted_types()
        unreachable = {
            t.name for t in STRONG_EVIDENCE if t.name not in emitted
        }
        self.assertEqual(
            unreachable, set(),
            f"these are declared STRONG but no worker emits them: "
            f"{sorted(unreachable)} — a strong signal that can never "
            f"fire inflates the promotion table",
        )

    def test_every_declared_type_is_used_or_explicitly_reserved(self):
        emitted = _emitted_types()
        # EXCEPTION / SPECIAL are raised by the orchestrator's
        # self-pair guard, not by a worker, so they are legitimate
        # without a worker emitter.
        orchestrator_raised = {"EXCLUSION", "SPECIAL"}
        unused = {
            t.name for t in EvidenceType
            if t.name not in emitted and t.name not in orchestrator_raised
        }
        self.assertEqual(unused, set(),
                         f"declared but never produced: {sorted(unused)}")

    def test_the_removed_types_are_gone(self):
        """LATERAL_2HOP must not come back as a bare declaration.

        v0.7.5 removed both LATERAL_2HOP and FRAMEWORK_GUIDED because
        neither had a worker. v0.7.8 reinstated FRAMEWORK_GUIDED *with*
        an implementation, which is exactly what the removal note asked
        for; LATERAL_2HOP needs a real two-hop traversal that
        LateralWorker does not implement, so it stays removed.
        """
        self.assertFalse(
            hasattr(EvidenceType, "LATERAL_2HOP"),
            "LATERAL_2HOP may return only as a genuine A->B->C traversal, "
            "not as a declaration LateralWorker cannot back",
        )


if __name__ == "__main__":
    unittest.main()