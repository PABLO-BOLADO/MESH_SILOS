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

from silos.core import STRONG_EVIDENCE, EvidenceType

WORKER_DIR = Path(__file__).resolve().parents[2] / "silos" / "matching" / "workers"


class _StubMeta:
    """Minimal stand-in: the scan only looks at class names."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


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
        for name in ("LATERAL_2HOP", "FRAMEWORK_GUIDED"):
            self.assertFalse(
                hasattr(EvidenceType, name),
                f"{name} was removed in v0.7.5 as a declared-but-unreachable "
                f"strong signal; it may return only as a real worker",
            )


if __name__ == "__main__":
    unittest.main()