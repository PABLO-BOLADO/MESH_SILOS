"""Readiness scores must be able to fail, and must say when they cannot.

``mesh_silos verify`` used to emit four hardcoded scores. The module then grew
derived controls, but two escapes survived: a control whose ``passed`` was
the literal ``True``, and a LOPDGDD score computed from the RGPD control
list verbatim. Both are the same defect — a number that cannot distinguish
a good run from a bad one.

These tests are the mechanical guard:

* no control may pass or fail on a literal, whatever its inputs;
* a control we could not measure must be marked unassessed and excluded
  from the score, not counted as a pass;
* no two frameworks may be computed from the same control list.
"""

from __future__ import annotations

import ast
import inspect
import unittest
from pathlib import Path

from mesh_silos.compliance import readiness
from mesh_silos.compliance.readiness import Control, assess
from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType


def _pair(*types: EvidenceType) -> CandidatePair:
    return CandidatePair(
        left=ColumnRef(silo="a", asset="t", column="x"),
        right=ColumnRef(silo="b", asset="t", column="x"),
        evidence=tuple(Evidence("w", 1.0, "d", t) for t in types),
    )


def _source() -> str:
    return Path(inspect.getfile(readiness)).read_text(encoding="utf-8")


class TestNoControlCanPassUnconditionally(unittest.TestCase):

    def test_no_control_passes_on_a_literal(self):
        """``passed=True`` as a constant is a guaranteed point of score."""
        tree = ast.parse(_source())
        offenders = []
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call)
                    and getattr(node.func, "id", "") == "Control"):
                continue
            kwargs = {k.arg: k.value for k in node.keywords}
            passed = kwargs.get("passed")
            if isinstance(passed, ast.Constant) and isinstance(passed.value, bool):
                key = kwargs.get("key")
                name = key.value if isinstance(key, ast.Constant) else "?"
                offenders.append((name, passed.value))
        self.assertEqual(
            offenders, [],
            "controls that pass/fail on a literal cannot be evidence: "
            f"{offenders}",
        )

    def test_every_control_has_a_why(self):
        for c in assess([]).controls:
            with self.subTest(control=c.key):
                self.assertTrue(c.why.strip(), f"{c.key} has no rationale")
                self.assertGreater(c.weight, 0, f"{c.key} carries no weight")

    def test_unassessed_controls_are_excluded_not_counted(self):
        """An unmeasured control must not hand its framework free credit."""
        r = assess([], excluded=5, reduced=5, audit_entries=10,
                   audit_chain_intact=True)
        unassessed = [c for c in r.controls if not c.assessed]
        self.assertTrue(unassessed, "expected at least one unassessed control")
        for c in unassessed:
            self.assertFalse(c.passed, f"{c.key} is unassessed but reports a pass")
            # The reason is surfaced to the auditor, so it must say why the
            # control could not be measured.
            self.assertTrue(
                c.why.strip(), f"{c.key} is unassessed without a stated reason"
            )

    def test_scoring_a_framework_of_only_unassessed_controls_is_zero(self):
        """`assessed=False` on every control must not divide to 1.0."""
        only_unassessed = [
            Control("x.y", True, 1.0, "NOT ASSESSED. no input observes it.",
                    {}, assessed=False),
        ]
        self.assertEqual(readiness._score(only_unassessed), 0.0)


class TestFrameworksAreIndependent(unittest.TestCase):

    def _framework_controls(self, r) -> dict[str, list[Control]]:
        out: dict[str, list[Control]] = {}
        for c in r.controls:
            framework = c.key.split(".", 1)[0]
            out.setdefault(framework, []).append(c)
        return out

    def test_no_framework_scores_from_another_framework_controls(self):
        """LOPDGDD used to be `_score([x for x in c if rgpd.])` — the same
        number wearing a different name.

        Checked on the AST rather than the source text, so the module
        docstring can *describe* the old defect without tripping the test.
        """
        tree = ast.parse(_source())
        fn = next(
            n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "assess"
        )
        for node in ast.walk(fn):
            # Each `X = _score([... if x.key.startswith("F.")])` must filter
            # on the framework whose score it produces.
            if not (isinstance(node, ast.Assign)
                    and isinstance(node.value, ast.Call)
                    and getattr(node.value.func, "id", "") == "_score"):
                continue
            target = node.targets[0].id
            expected = target.removesuffix("_score").replace("_", "_")
            filters = [
                call.args[0].value
                for call in ast.walk(node.value)
                if isinstance(call, ast.Call)
                and getattr(call.func, "attr", "") == "startswith"
                and call.args
                and isinstance(call.args[0], ast.Constant)
            ]
            with self.subTest(score=target):
                self.assertTrue(filters, f"{target} scores an unfiltered list")
                for f in filters:
                    self.assertTrue(
                        f.startswith(expected),
                        f"{target} is computed from {f!r} controls",
                    )

    def test_lopdgdd_is_not_a_copy_of_rgpd(self):
        r = assess([_pair(EvidenceType.IDENTIFIER)], excluded=3, reduced=2,
                   audit_entries=7, audit_chain_intact=True)
        per = self._framework_controls(r)
        self.assertNotEqual(
            {c.key for c in per.get("rgpd", [])},
            {c.key for c in per.get("lopdgdd", [])},
        )
        d = r.as_dict()
        self.assertFalse(d["assessed"]["lopdgdd"], d["notes"]["lopdgdd"])
        self.assertEqual(d["lopdgdd_score"], 0.0)
        self.assertIn("not assessed", d["notes"]["lopdgdd"].lower())

    def test_all_four_frameworks_report_their_assessed_flag(self):
        d = assess([], audit_entries=1).as_dict()
        self.assertEqual(
            set(d["assessed"]), {"rgpd", "lopdgdd", "eu_ai_act", "ens"}
        )
        for framework, ok in d["assessed"].items():
            with self.subTest(framework=framework):
                self.assertIsInstance(ok, bool)

    def test_every_unassessed_control_is_surfaced_in_the_dict(self):
        d = assess([]).as_dict()
        surfaced = {n["key"] for n in d["not_assessed"]}
        expected = {c.key for c in assess([]).controls if not c.assessed}
        self.assertEqual(surfaced, expected)
        self.assertTrue(surfaced, "a control that cannot be scored must say so")


class TestScoresRespondToEvidence(unittest.TestCase):

    def test_ens_score_reacts_to_a_broken_chain(self):
        good = assess([], audit_chain_intact=True, audit_entries=3).as_dict()
        bad = assess([], audit_chain_intact=False, audit_entries=3).as_dict()
        self.assertGreater(good["ens_media_score"], bad["ens_media_score"])

    def test_rgpd_score_reacts_to_exclusion_and_audit_evidence(self):
        strong = assess([_pair(EvidenceType.IDENTIFIER)], excluded=4, reduced=2,
                        audit_entries=9).as_dict()
        weak = assess([_pair(EvidenceType.DISTRIBUTION)], audit_entries=0).as_dict()
        self.assertGreater(strong["rgpd_score"], weak["rgpd_score"])

    def test_empty_run_scores_zero_not_full_marks(self):
        d = assess([]).as_dict()
        for key in ("rgpd_score", "eu_ai_act_score", "ens_media_score"):
            with self.subTest(score=key):
                self.assertGreaterEqual(d[key], 0.0)
                self.assertLess(d[key], 1.0, f"{key} read as fully compliant")


if __name__ == "__main__":
    unittest.main()