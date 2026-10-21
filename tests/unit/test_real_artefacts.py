"""Tests for the real-artefact generators (master prompt §9)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.outputs.real_artefacts import (
    write_compliance_readiness_html,
    write_executive_summary_html,
    write_fk_candidates_csv,
    write_golden_records_csv,
    write_temporal_windows_csv,
    write_translation_tables,
    write_validation_rules_yaml,
)


def _pair(promo: str, ls: str, la: str, lc: str, rs: str, ra: str, rc: str) -> CandidatePair:
    if promo == "MATCH":
        evs = (Evidence("identifier_worker_v1", 1.0, "match", EvidenceType.IDENTIFIER),)
    elif promo == "FK_STRUCTURAL":
        evs = (Evidence("structural_worker_v1", 0.9, "fk", EvidenceType.FK_STRUCTURAL),)
    elif promo == "TEMPORAL":
        evs = (Evidence("temporal_worker_v1", 0.7, "ts", EvidenceType.TEMPORAL),)
    else:
        evs = ()
    return CandidatePair(
        left=ColumnRef(silo=ls, asset=la, column=lc),
        right=ColumnRef(silo=rs, asset=ra, column=rc),
        evidence=evs,
    )


def _values_provider(*args, **kwargs):
    return iter([f"v_{i}" for i in range(3)])


class TestArtefacts(unittest.TestCase):

    def test_golden_records(self):
        pairs = [_pair("MATCH", "a", "t", "email", "b", "t", "contact_email")]
        with tempfile.TemporaryDirectory() as d:
            p = write_golden_records_csv(pairs, Path(d))
            self.assertTrue(p.exists())
            text = p.read_text(encoding="utf-8")
            self.assertIn("concept_id", text.split("\n")[0])

    def test_validation_rules_yaml(self):
        pairs = [_pair("MATCH", "a", "t", "email", "b", "t", "contact_email")]
        with tempfile.TemporaryDirectory() as d:
            p = write_validation_rules_yaml(pairs, Path(d))
            self.assertTrue(p.exists())
            self.assertIn("expectations", p.read_text(encoding="utf-8"))

    def test_fk_candidates(self):
        pairs = [_pair("MATCH", "a", "t", "iban", "b", "t", "iban"),
                _pair("FK_STRUCTURAL", "a", "t", "iban", "b", "t", "iban")]
        with tempfile.TemporaryDirectory() as d:
            p = write_fk_candidates_csv(pairs, Path(d))
            self.assertTrue(p.exists())

    def test_temporal_windows(self):
        pairs = [_pair("TEMPORAL", "a", "t", "open_date", "b", "t", "open_date")]
        with tempfile.TemporaryDirectory() as d:
            p = write_temporal_windows_csv(pairs, Path(d))
            self.assertTrue(p.exists())

    def test_translation_tables_no_provider(self):
        pairs = [_pair("MATCH", "a", "t", "segmento", "b", "t", "segment")]
        with tempfile.TemporaryDirectory() as d:
            out = write_translation_tables(pairs, Path(d))
            self.assertEqual(out, [])

    def test_the_empty_group_explains_itself(self):
        """The directory is not mute: it says what would populate it.

        BACK-B3 §3 measured that no shipped command passes a `fetch_values`
        provider, so every real run leaves this directory empty. An empty folder
        that says nothing is indistinguishable from one nobody looked at.
        """
        from mesh_silos.outputs.artefact_set import GROUP_EXPLANATION_NAME

        pairs = [_pair("MATCH", "a", "t", "segmento", "b", "t", "segment")]
        with tempfile.TemporaryDirectory() as d:
            write_translation_tables(pairs, Path(d))
            readme = Path(d) / "translation_tables" / GROUP_EXPLANATION_NAME
            self.assertTrue(readme.is_file(), sorted(p.name for p in (Path(d) / "translation_tables").iterdir()))
            text = readme.read_text(encoding="utf-8")
            flat = " ".join(text.split())
            self.assertIn("fetch_values", flat)
            self.assertIn("cli.py", flat)
            # It must not read as an artefact of the group.
            self.assertIn("not count it as a translation table", flat)

    def test_the_explanation_is_not_returned_as_a_table(self):
        """The return value is "tables written", and an explanation is not one."""
        pairs = [_pair("MATCH", "a", "t", "segmento", "b", "t", "segment")]
        with tempfile.TemporaryDirectory() as d:
            with_provider = write_translation_tables(
                pairs, Path(d), fetch_values=_values_provider)
            names = [p.name for p in with_provider]
            self.assertTrue(names, "no table was written")
            self.assertNotIn("README.txt", names)

    def test_the_explanation_is_byte_reproducible(self):
        """No timestamp in it, so the checksum manifest stays stable."""
        pairs = [_pair("MATCH", "a", "t", "segmento", "b", "t", "segment")]
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            write_translation_tables(pairs, Path(d1))
            write_translation_tables(pairs, Path(d2))
            one = (Path(d1) / "translation_tables" / "README.txt").read_bytes()
            two = (Path(d2) / "translation_tables" / "README.txt").read_bytes()
            self.assertEqual(one, two)

    def test_translation_tables_with_provider(self):
        pairs = [_pair("MATCH", "a", "t", "segmento", "b", "t", "segment")]
        with tempfile.TemporaryDirectory() as d:
            out = write_translation_tables(pairs, Path(d), fetch_values=_values_provider)
            self.assertTrue(len(out) >= 1)
            for f in out:
                self.assertTrue(f.exists())

    def test_executive_summary_html(self):
        pairs = [_pair("MATCH", "a", "t", "email", "b", "t", "contact_email")]
        with tempfile.TemporaryDirectory() as d:
            p = write_executive_summary_html(pairs, Path(d))
            self.assertTrue(p.exists())
            text = p.read_text(encoding="utf-8")
            self.assertIn("Executive summary", text)
            self.assertIn("MATCH", text)

    def test_compliance_readiness_html(self):
        with tempfile.TemporaryDirectory() as d:
            p = write_compliance_readiness_html(Path(d), compliance={
                "rgpd_score": 0.9, "lopdgdd_score": 0.8,
                "eu_ai_act_score": 0.7, "ens_media_score": 0.6,
            })
            self.assertTrue(p.exists())
            text = p.read_text(encoding="utf-8")
            self.assertIn("RGPD", text)
            self.assertIn("90", text)


if __name__ == "__main__":
    unittest.main()