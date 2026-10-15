"""The readiness HTML must explain itself, not just carry a number.

## The defect this guards

Two commands, one ``weave.json``::

    mesh_silos verify -> compliance_readiness.html reports RGPD 100.0%
    mesh_silos export -> compliance_readiness.html reports RGPD 60.0%

The same underlying data, two numbers, and nothing in the artefact saying
why. A reader comparing the two outputs cannot tell which is right, so the
reasonable conclusion is that one of them is broken.

Two things had to be true of the writer for that to happen:

* ``readiness`` attaches a long ``why`` to every ``assessed=False`` control
  — *not measured, and here is why* — and the writer dropped it, so the
  score moved and the reason did not;
* the writer looked up ``ens_score`` while ``readiness`` publishes
  ``ens_media_score``. ENS therefore rendered "not assessed" on every run,
  including runs where ``ens.integrity_chain`` had genuinely been measured
  from the signed audit log. That is the flattening this file exists to
  prevent: a measured control must never be indistinguishable from one
  nobody looked at.

## What is asserted here

The scores themselves are **not** touched by this file, and are asserted
unchanged: a lower honestly-labelled score is correct, a matching score
obtained by scoring something nobody observed would be the same defect.
The tests render real artefacts from the real ``assess()`` output and read
the HTML back.
"""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from mesh_silos.compliance.readiness import assess
from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.outputs.real_artefacts import write_compliance_readiness_html


def _pair(*types: EvidenceType) -> CandidatePair:
    return CandidatePair(
        left=ColumnRef(silo="a", asset="t", column="x"),
        right=ColumnRef(silo="b", asset="t", column="y"),
        evidence=tuple(Evidence("w", 1.0, "d", t) for t in types),
    )


def _verify_like() -> dict:
    """The readiness dict ``mesh_silos verify`` produces on a real run."""
    return assess(
        [_pair(EvidenceType.VALUE_OVERLAP), _pair(EvidenceType.IDENTIFIER)],
        pii_flags=3,
        excluded=1,
        reduced=1,
        audit_entries=28,
        audit_chain_intact=True,
    ).as_dict()


def _export_like() -> dict:
    """The readiness dict ``mesh_silos export`` produces from a weave.json.

    Same fixture, no signatures and no signed log in the serialised graph:
    exactly the asymmetry that made the two artefacts disagree.
    """
    data = assess(
        [_pair(EvidenceType.VALUE_OVERLAP), _pair(EvidenceType.IDENTIFIER)],
        pii_flags=0,        # not derivable from weave.json
        excluded=0,
        reduced=0,
        audit_entries=0,    # no signed log in this path
        audit_chain_intact=False,
    ).as_dict()
    data["note"] = (
        "Computed from weave.json only. Column-level PII flags and the "
        "signed audit chain are not present in the serialised graph, so "
        "the RGPD PII and ENS integrity controls are reported as unmet "
        "rather than assumed. Run `mesh_silos verify` for the full assessment."
    )
    return data


def _render(compliance: dict) -> str:
    with tempfile.TemporaryDirectory() as d:
        path = write_compliance_readiness_html(Path(d), compliance=compliance)
        return path.read_text(encoding="utf-8")


def _scores_in(html: str) -> dict[str, str]:
    """Framework -> the text rendered in its score cell."""
    found = dict(re.findall(
        r"<tr><td>([A-Za-z \-]+)</td><td[^>]*>([^<]*)</td>", html))
    return {k.strip(): v.strip() for k, v in found.items()}


class TestEveryControlCarriesItsStatus(unittest.TestCase):

    def test_a_not_assessed_control_is_marked_and_its_reason_rendered(self):
        """The headline defect: the note existed in the data and was dropped."""
        html = _render(_verify_like())

        self.assertIn("ens.no_data_movement", html)
        self.assertIn("NOT ASSESSED", html)
        # The control's own `why`, in full — not a generic placeholder.
        self.assertIn(
            "no input to assess() observes the artefacts written to disk",
            html,
        )
        self.assertIn("excluded from the score", html)

    def test_no_control_is_silently_folded_into_a_percentage(self):
        """Each control gets its own row and its own verdict."""
        html = _render(_verify_like())
        for control in _verify_like()["controls"]:
            self.assertIn(control["key"], html, f"{control['key']} missing")

        # One row per control, each carrying a status.
        statuses = re.findall(r'<td class="status">([^<]+)</td>', html)
        self.assertEqual(len(statuses), len(_verify_like()["controls"]))
        self.assertTrue(any("NOT ASSESSED" in s for s in statuses))
        self.assertTrue(any("assessed — passed" in s for s in statuses))

    def test_an_assessed_control_is_distinguishable_from_one_that_is_not(self):
        """Flattening every control to "unknown" would destroy the signal.

        A DPO has to be able to see that the signed-chain control was
        genuinely read, *and* that the data-movement control was not.
        """
        html = _render(_verify_like())

        chain = re.search(
            r"<code>ens\.integrity_chain</code></td><td class=\"status\">([^<]+)<",
            html)
        movement = re.search(
            r"<code>ens\.no_data_movement</code></td><td class=\"status\">([^<]+)<",
            html)
        self.assertIsNotNone(chain, "ens.integrity_chain row missing")
        self.assertIsNotNone(movement, "ens.no_data_movement row missing")
        self.assertIn("assessed — passed", chain.group(1))
        self.assertNotIn("NOT ASSESSED", chain.group(1))
        self.assertIn("NOT ASSESSED", movement.group(1))

    def test_evidence_is_shown_so_a_number_can_be_traced_to_an_input(self):
        html = _render(_verify_like())
        self.assertIn("audit_entries=28", html)
        self.assertIn("entries=28", html)


class TestTheTwoCommandsDifferenceIsExplainedInThePage(unittest.TestCase):

    def test_the_export_artefact_states_its_own_blind_spot(self):
        """``_readiness_for_pairs`` writes this note; the writer dropped it."""
        html = _render(_export_like())
        self.assertIn("Computed from weave.json only", html)
        self.assertIn("mesh_silos verify", html)

    def test_both_artefacts_carry_the_pii_flags_asymmetry(self):
        """0 flags means 'none found' in verify and 'not read' in export."""
        for name, data in (("verify", _verify_like()), ("export", _export_like())):
            html = _render(data)
            self.assertIn("pii_flags", html, f"{name}: pii_flags note missing")
            self.assertIn("not measured", html, f"{name}: asymmetry unstated")

    def test_the_page_states_why_the_commands_differ_without_leaving_it(self):
        for name, data in (("verify", _verify_like()), ("export", _export_like())):
            html = _render(data)
            self.assertIn("How to read this report", html, name)
            self.assertIn("weave.json", html, name)

    def test_the_run_scope_note_is_escaped_not_injected(self):
        data = _export_like()
        data["note"] = "b <script>alert(1)</script> & counted"
        html = _render(data)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)


class TestScoresDoNotMove(unittest.TestCase):

    def test_the_scores_are_unchanged_by_the_rendering_fix(self):
        """The fix is rendering only. The numbers must be identical."""
        for name, data in (("verify", _verify_like()), ("export", _export_like())):
            self.assertEqual(
                _scores_in(_render(data)),
                {
                    "RGPD": f"{data['rgpd_score'] * 100:.1f}%",
                    "EU AI Act": f"{data['eu_ai_act_score'] * 100:.1f}%",
                    # ENS publishes ens_media_score; a writer that looks up
                    # "ens_score" renders this "not assessed" on every run,
                    # hiding a control that *was* measured.
                    "ENS-media": f"{data['ens_media_score'] * 100:.1f}%",
                    "LOPDGDD": "not assessed",
                },
                f"{name}: rendered scores drifted from the readiness dict",
            )

    def test_the_lower_export_score_is_kept_not_smoothed_away(self):
        """A difference that is explained must not be made to disappear."""
        self.assertNotEqual(
            _scores_in(_render(_export_like()))["RGPD"],
            _scores_in(_render(_verify_like()))["RGPD"],
        )

    def test_a_framework_with_nothing_measured_shows_no_percentage(self):
        """LOPDGDD has no measurable control: it must not print 0.0%."""
        html = _render(_verify_like())
        self.assertEqual(_scores_in(html)["LOPDGDD"], "not assessed")
        row = re.search(r"<tr><td>LOPDGDD</td>.*?</tr>", html).group(0)
        self.assertNotIn("%", row)

    def test_a_partly_assessed_framework_shows_its_score_and_says_so(self):
        """ENS is 1-of-2: the number must not stand alone."""
        html = _render(_verify_like())
        row = re.search(r"<tr><td>ENS-media</td>.*?</tr>", html).group(0)
        self.assertIn("PARTIAL", row)
        self.assertIn("1 of 2", row)
        self.assertIn("ens.no_data_movement", row)

    def test_a_scores_only_dict_still_renders(self):
        """Back-compat: callers that pass bare scores get the old behaviour."""
        html = _render({
            "rgpd_score": 0.9, "lopdgdd_score": 0.8,
            "eu_ai_act_score": 0.7, "ens_media_score": 0.6,
        })
        self.assertEqual(_scores_in(html)["RGPD"], "90.0%")
        self.assertEqual(_scores_in(html)["ENS-media"], "60.0%")
        # No control data was supplied, so there is nothing to itemise.
        self.assertNotIn('<td class="status">', html)


if __name__ == "__main__":
    unittest.main()