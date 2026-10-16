"""The artefact set has one definition, and the numbers in it are measured.

Three defects are pinned here. All three were live in v0.8.65 and none of them
had a test, which is the only reason they were live.

**The artefact set diverged between paths.** ``cmd_export``'s docstring claimed
export and verify rendered "the same set from the same source"; it did not, and
nothing checked. `export` wrote ten artefacts and `verify` sixteen, and the gap
was the compliance bundle. See
``tests/integration/test_artefact_set_parity.py`` for the command-level check;
:class:`TestTheSetIsDeclared` here pins the declaration itself.

**The DPIA reported payroll exclusions and Art. 9 reductions as structural
zeros.** The generators count promotions in the list they are handed, and both
callers handed them the *promoted* subset — from which EXCLUDED and REDUCED are
excluded by definition. So the DPIA printed ``EXCLUDED=0`` and "0 pair(s)
excluded this run" while a payroll column had been detected and withheld.
:class:`TestCountsAreNotStructural` builds the case and asserts the difference.

**The identity fields were not settable.** The DPA shipped
``Controller: __TODO__: controller name`` and the DPIA shipped
``Project: default`` — the second being the same defect wearing a friendlier
face, since a reader cannot tell "a project called default" from "no name was
supplied". Both are now markers with a flag to clear them, and
:class:`TestPlaceholdersAreClearable` asserts the clearing.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import mesh_silos.outputs.artefact_set as artefact_set
from mesh_silos.compliance.identity import (
    CONTROLLER_PLACEHOLDER,
    PROJECT_PLACEHOLDER,
    DocumentIdentity,
    named_project,
    project_name,
)
from mesh_silos.compliance.generators import write_dpa, write_dpia
from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.outputs.artefact_set import (
    MANIFEST_NAME,
    NOT_HASHED,
    NOT_IN_MANIFEST,
    PRODUCED_BY_EVERY_PATH,
    VERIFY_ONLY,
    write_checksum_manifest,
    write_compliance_documents,
)


def _pair(left: str, right: str, kind: EvidenceType) -> CandidatePair:
    return CandidatePair(
        ColumnRef("bank", "customers", left),
        ColumnRef("bank", "crm", right),
        (Evidence(worker_id="unit", score=1.0, rationale="unit-test", evidence_type=kind),),
    )


class TestTheSetIsDeclared(unittest.TestCase):
    """`PRODUCED_BY_EVERY_PATH` is the single definition, and it is honest."""

    def test_the_declared_set_is_not_empty_and_has_no_duplicates(self):
        self.assertGreater(len(PRODUCED_BY_EVERY_PATH), 5)
        self.assertEqual(
            len(set(PRODUCED_BY_EVERY_PATH)), len(PRODUCED_BY_EVERY_PATH),
            "a duplicated entry would make a parity check pass while an artefact "
            "is missing",
        )

    def test_the_compliance_bundle_and_the_manifest_are_in_it(self):
        # These two are the whole point: they were the six-file gap between
        # `export` and `verify` from v0.7.1 to v0.8.66, and they are the ones a
        # future edit would drop again.
        self.assertIn(f"{artefact_set.COMPLIANCE_DIRNAME}/", PRODUCED_BY_EVERY_PATH)
        self.assertIn(MANIFEST_NAME, PRODUCED_BY_EVERY_PATH)

    def test_the_timestamped_artefacts_are_documented_not_hashed(self):
        # A manifest whose purpose is to prove the set is unchanged, and which
        # changes every run, certifies nothing. So the two timestamped artefacts
        # must be named and reasoned — in the product code, which is where a
        # writer can see them, not only in a test.
        self.assertTrue(NOT_HASHED)
        for name, reason in NOT_HASHED:
            self.assertGreater(
                len(reason), 40,
                f"{name} is excluded from the manifest without a real reason",
            )

    def test_the_not_in_manifest_set_matches_the_explanation(self):
        documented = {name for name, _reason in NOT_HASHED}
        for name in documented:
            self.assertIn(
                name, NOT_IN_MANIFEST,
                f"{name} is explained in NOT_HASHED but not enforced by "
                f"NOT_IN_MANIFEST, so a writer could still hash it",
            )

    def test_no_artefact_is_both_shared_and_verify_only(self):
        shared = set(PRODUCED_BY_EVERY_PATH)
        for name, _reason in VERIFY_ONLY:
            self.assertNotIn(name, shared, f"{name} cannot be both")

    def test_every_verify_only_artefact_says_why(self):
        # `VERIFY_ONLY` is an exclusion list, and an exclusion without a reason
        # is how a real gap gets waved through. Each entry must explain itself.
        self.assertTrue(VERIFY_ONLY)
        for name, reason in VERIFY_ONLY:
            self.assertTrue(name)
            self.assertGreater(
                len(reason), 40,
                f"{name} is excluded from the shared set without a real reason",
            )


class TestCountsAreNotStructural(unittest.TestCase):
    """The DPIA must count what happened, not what it was handed."""

    def _dpia(self, pairs: list[CandidatePair], **kwargs) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_dpia(None, pairs, Path(tmp), **kwargs)
            return path.read_text(encoding="utf-8")

    def _assessed_line(self, text: str) -> str:
        return next(l for l in text.splitlines() if "Pairs assessed" in l)

    def _payroll_line(self, text: str) -> str:
        return next(l for l in text.splitlines() if "Payroll disclosure" in l)

    def test_an_excluded_pair_is_counted_when_the_full_list_is_passed(self):
        excluded = _pair("nomina", "payroll_ref", EvidenceType.EXCLUSION)
        matched = _pair("dni", "doc_number", EvidenceType.IDENTIFIER)
        self.assertEqual(excluded.promotion, "EXCLUDED")
        self.assertEqual(matched.promotion, "MATCH")

        text = self._dpia([matched, excluded])
        self.assertIn("EXCLUDED=1", self._assessed_line(text))
        self.assertIn("1 pair(s) excluded this run", self._payroll_line(text))

    def test_the_promoted_subset_would_report_the_exclusion_as_zero(self):
        """The regression, stated as the input that produced it.

        This is what both commands passed until v0.8.66. It is asserted rather
        than described because "pass `promoted`" looks harmless at a call site:
        the parameter is named `pairs` and the subset is *a* list of pairs.
        """
        excluded = _pair("nomina", "payroll_ref", EvidenceType.EXCLUSION)
        matched = _pair("dni", "doc_number", EvidenceType.IDENTIFIER)
        promoted = [p for p in (matched, excluded) if p.promotion in {"MATCH", "CANDIDATE_LIKELY"}]

        text = self._dpia(promoted)
        self.assertIn("EXCLUDED=0", self._assessed_line(text))
        self.assertIn("0 pair(s) excluded this run", self._payroll_line(text))

    def test_the_art_9_reduction_is_counted_too(self):
        reduced = _pair("salud", "diagnostico", EvidenceType.SPECIAL)
        self.assertEqual(reduced.promotion, "REDUCED")
        text = self._dpia([_pair("dni", "doc", EvidenceType.IDENTIFIER), reduced])
        self.assertIn("REDUCED=1", self._assessed_line(text))

    def test_the_helper_passes_the_full_list_through(self):
        """`write_compliance_documents` must not filter to promoted itself.

        The defect was introduced at the call sites, so the helper is where the
        filtering would come back: a future edit adding `promoted_pairs(...)`
        inside it would restore the structural zero with no call-site change.
        """
        excluded = _pair("nomina", "payroll_ref", EvidenceType.EXCLUSION)
        matched = _pair("dni", "doc_number", EvidenceType.IDENTIFIER)
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_compliance_documents(
                Path(tmp), pairs=[matched, excluded], identity=DocumentIdentity()
            )
            dpia = next(p for p in paths if p.name == "DPIA.md").read_text(encoding="utf-8")
        self.assertIn("EXCLUDED=1", self._assessed_line(dpia))


class TestPlaceholdersAreClearable(unittest.TestCase):
    def test_the_placeholders_are_not_plausible_values(self):
        # A DPA that invents a Controller forges the document whose entire
        # function is to record who the parties are. So the fallback must be
        # unmistakable, and it must not look like a name.
        for marker in (CONTROLLER_PLACEHOLDER, PROJECT_PLACEHOLDER):
            self.assertIn("__TODO__", marker)
            self.assertTrue(marker.startswith("__"), marker)

    def test_the_project_name_is_no_longer_the_literal_default(self):
        # It shipped as `getattr(project, "name", "default")`, which reads as a
        # real project called "default" rather than as a value nobody supplied.
        self.assertNotEqual(project_name(None), "default")
        self.assertEqual(project_name(None), PROJECT_PLACEHOLDER)

    def test_the_dpa_carries_the_controller_when_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_dpa(None, Path(tmp), controller="ACME Bank SA", processor="PABLO-BOLADO")
            text = path.read_text(encoding="utf-8")
        self.assertIn("**Controller**: ACME Bank SA", text)
        self.assertNotIn(CONTROLLER_PLACEHOLDER, text)

    def test_the_dpa_carries_the_marker_when_not_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_dpa(None, Path(tmp))
            text = path.read_text(encoding="utf-8")
        self.assertIn(CONTROLLER_PLACEHOLDER, text)

    def test_the_dpia_carries_the_project_name_when_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_dpia(named_project(DocumentIdentity(project_name="Fusion ES/PT")),
                              [], Path(tmp))
            text = path.read_text(encoding="utf-8")
        self.assertIn("**Project**: Fusion ES/PT", text)
        self.assertNotIn(PROJECT_PLACEHOLDER, text)

    def test_the_identity_only_forwards_what_was_supplied(self):
        # Omitting an unset field leaves the generator's own default in charge,
        # so exactly one place decides each fallback.
        self.assertEqual(DocumentIdentity().generator_kwargs(), {})
        self.assertEqual(
            DocumentIdentity(controller="X").generator_kwargs(), {"controller": "X"}
        )
        self.assertNotIn("processor", DocumentIdentity(controller="X").generator_kwargs())


class TestChecksumManifest(unittest.TestCase):
    def test_it_hashes_what_it_is_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "a.csv").write_text("x", encoding="utf-8")
            (out / "b.html").write_text("y", encoding="utf-8")
            manifest = write_checksum_manifest(out, [out / "a.csv", out / "b.html"])
            text = (out / MANIFEST_NAME).read_text(encoding="utf-8")
        self.assertEqual(len(manifest), 2)
        self.assertIn("a.csv", text)
        self.assertIn("b.html", text)

    def test_a_missing_artefact_raises_rather_than_being_skipped(self):
        # A manifest that omits what it could not read cannot be checked for
        # completeness, and completeness is the only thing it is for.
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            with self.assertRaises(FileNotFoundError) as ctx:
                write_checksum_manifest(out, [out / "nope.csv"])
            self.assertIn("completeness", str(ctx.exception))

    def test_relative_names_not_absolute_paths(self):
        # The manifest travels with the output directory; an absolute path in it
        # would record the machine that built the set rather than the set.
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "a.csv").write_text("x", encoding="utf-8")
            write_checksum_manifest(out, [out / "a.csv"])
            line = (out / MANIFEST_NAME).read_text(encoding="utf-8").strip()
        self.assertTrue(line.endswith("  a.csv"), line)


if __name__ == "__main__":
    unittest.main()
