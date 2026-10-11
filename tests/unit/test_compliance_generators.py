"""Unit tests for the compliance generators."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from silos_mesh.compliance.generators import (
    write_compliance_bundle, write_dpia, write_dpa,
    write_eu_ai_act_annex_iv, write_ens_readiness,
)
from silos_mesh.core import CandidatePair, ColumnRef, Evidence, EvidenceType


def _pair(promo: str, ls: str, la: str, lc: str, rs: str, ra: str, rc: str) -> CandidatePair:
    """Construct a CandidatePair whose promotion matches ``promo``.

    Promotion is computed from evidence (master prompt §6), so we
    construct the right evidence composition to land each tier:

    * MATCH: 1 IDENTIFIER evidence (strong)
    * CANDIDATE_LIKELY: 2 medium evidences (DISTRIBUTION + PATTERN)
    * EXCLUDED: 1 EXCLUSION evidence
    """
    if promo == "MATCH":
        evs = (Evidence("identifier_worker_v1", 1.0, "content match", EvidenceType.IDENTIFIER),)
    elif promo == "CANDIDATE_LIKELY":
        evs = (
            Evidence("distribution_worker_v1", 0.6, "shape match", EvidenceType.DISTRIBUTION),
            Evidence("pattern_worker_v1", 0.5, "name match", EvidenceType.PATTERN),
        )
    elif promo == "EXCLUDED":
        evs = (Evidence("payroll_guard", 1.0, "payroll hit", EvidenceType.EXCLUSION),)
    else:
        evs = ()
    return CandidatePair(
        left=ColumnRef(silo=ls, asset=la, column=lc),
        right=ColumnRef(silo=rs, asset=ra, column=rc),
        evidence=evs,
    )


class _ProjectStub:
    def __init__(self, name: str = "test") -> None:
        self.name = name
        self.audit_entries = [{"kind": "k", "payload": {}} for _ in range(3)]


class TestDPG(unittest.TestCase):

    def test_dpia_has_required_sections(self):
        pairs = [_pair("MATCH", "a", "t", "x", "b", "t", "x"),
                 _pair("EXCLUDED", "a", "t", "salario", "b", "t", "salario")]
        with tempfile.TemporaryDirectory() as d:
            p = write_dpia(_ProjectStub(), pairs, Path(d))
            text = p.read_text(encoding="utf-8")
            for marker in ("Article 35 RGPD", "Necessity", "Risks",
                           "Measures", "Safeguards", "Annex"):
                self.assertIn(marker, text)

    def test_dpa_has_required_clauses(self):
        with tempfile.TemporaryDirectory() as d:
            p = write_dpa(_ProjectStub(), Path(d))
            text = p.read_text(encoding="utf-8")
            for marker in ("Article 28", "Controller", "Processor",
                           "Sub-processors", "Security"):
                self.assertIn(marker, text)


class TestEUAIActAnnexIV(unittest.TestCase):

    def test_json_and_md_emitted(self):
        pairs = [_pair("MATCH", "a", "t", "x", "b", "t", "x")]
        with tempfile.TemporaryDirectory() as d:
            md = write_eu_ai_act_annex_iv(_ProjectStub(), pairs, Path(d))
            js = Path(d) / "annex_iv.json"
            self.assertTrue(md.exists())
            self.assertTrue(js.exists())
            payload = json.loads(js.read_text(encoding="utf-8"))
            # 0.2 added the machine-readable control_register so the JSON
            # cannot disagree with the DPIA about what is implemented.
            self.assertEqual(payload["schema_version"], "0.2")
            self.assertIn("control_register", payload)
            sections = [s["id"] for s in payload["annex_iv"]]
            self.assertEqual(sections, list(range(1, 9)))

    def test_metrics_reflect_pairs(self):
        pairs = (
            [_pair("MATCH", "a", "t", "x", "b", "t", "x")] * 2
            + [_pair("CANDIDATE_LIKELY", "a", "t", "y", "b", "t", "y")] * 3
            + [_pair("EXCLUDED", "a", "t", "salario", "b", "t", "salario")]
        )
        with tempfile.TemporaryDirectory() as d:
            write_eu_ai_act_annex_iv(_ProjectStub(), pairs, Path(d))
            payload = json.loads((Path(d) / "annex_iv.json").read_text(encoding="utf-8"))
            m = payload["metrics"]
            self.assertEqual(m["match"], 2)
            self.assertEqual(m["candidate_likely"], 3)
            self.assertEqual(m["excluded"], 1)


class TestENSReadiness(unittest.TestCase):

    def test_has_score_and_dimensions(self):
        pairs = [_pair("MATCH", "a", "t", "x", "b", "t", "x")]
        with tempfile.TemporaryDirectory() as d:
            p = write_ens_readiness(_ProjectStub(), pairs, Path(d))
            text = p.read_text(encoding="utf-8")
            self.assertIn("ENS-media", text)
            self.assertIn("Air-gap", text)
            self.assertIn("Score", text)
            self.assertIn("/ 100", text)


class TestBundle(unittest.TestCase):

    def test_bundle_writes_all_four(self):
        pairs = [_pair("MATCH", "a", "t", "x", "b", "t", "x")]
        with tempfile.TemporaryDirectory() as d:
            paths = write_compliance_bundle(_ProjectStub(), pairs, Path(d))
            self.assertEqual(len(paths), 4)
            names = sorted(p.name for p in paths)
            self.assertEqual(names, ["DPA.md", "DPIA.md", "annex_iv.md", "ens_readiness.md"])


if __name__ == "__main__":
    unittest.main()