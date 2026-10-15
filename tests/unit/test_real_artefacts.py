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