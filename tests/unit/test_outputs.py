"""Unit tests for the exporters."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

import pyarrow.parquet as pq

from silos_mesh.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from silos_mesh.outputs import write_crosswalk_csv, write_crosswalk_parquet, write_candidates_json
from silos_mesh.matching.evidence_graph import EvidenceGraph


def _pair(left: str, right: str, ev: Evidence | None = None) -> CandidatePair:
    a = ColumnRef(silo="A", asset="ta", column=left)
    b = ColumnRef(silo="B", asset="tb", column=right)
    if ev is None:
        ev = Evidence("identifier_worker_v1", 1.0, "both are email",
                      EvidenceType.IDENTIFIER)
    return CandidatePair(a, b, (ev,))


class TestCSVExport(unittest.TestCase):

    def test_round_trip(self):
        pairs = [
            _pair("email", "email"),
            _pair("phone", "phone"),
        ]
        import os
        fd, name = tempfile.mkstemp(suffix=".csv")
        os.close(fd)
        out = Path(name)
        try:
            write_crosswalk_csv(pairs, out)
            with out.open("r", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["promotion"], "MATCH")
            self.assertEqual(rows[0]["left_column"], "email")
        finally:
            out.unlink(missing_ok=True)


class TestParquetExport(unittest.TestCase):

    def test_round_trip(self):
        pairs = [_pair("email", "email")]
        import os
        fd, name = tempfile.mkstemp(suffix=".parquet")
        os.close(fd)
        out = Path(name)
        try:
            write_crosswalk_parquet(pairs, out)
            table = pq.read_table(out)
            self.assertEqual(table.num_rows, 1)
            self.assertIn("promotion", table.column_names)
        finally:
            out.unlink(missing_ok=True)


class TestJSONExport(unittest.TestCase):

    def test_has_by_promotion(self):
        g = EvidenceGraph()
        a = ColumnRef("A", "ta", "email")
        b = ColumnRef("B", "tb", "email")
        g.add(a, b, Evidence("w", 1.0, "both email", EvidenceType.IDENTIFIER))
        import os
        fd, name = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        out = Path(name)
        try:
            write_candidates_json(g, out)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertIn("by_promotion", payload)
            self.assertIn("MATCH", payload["by_promotion"])
            self.assertEqual(len(payload["by_promotion"]["MATCH"]), 1)
        finally:
            out.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()