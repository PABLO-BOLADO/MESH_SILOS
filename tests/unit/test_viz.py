"""Unit tests for the viz layer (map.html)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from silos_mesh.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from silos_mesh.viz import write_map_html


def _pair(left_col: str, right_col: str) -> CandidatePair:
    a = ColumnRef(silo="bank_es", asset="customers_es", column=left_col)
    b = ColumnRef(silo="bank_pt", asset="clientes_pt", column=right_col)
    return CandidatePair(a, b, (
        Evidence(
            "identifier_worker_v1", 1.0,
            f"both columns profile as {left_col} from content",
            EvidenceType.IDENTIFIER,
        ),
    ))


class TestMapHTML(unittest.TestCase):

    def test_self_contained_no_external(self):
        pairs = [_pair("email", "email"), _pair("phone", "phone")]
        import os
        fd, name = tempfile.mkstemp(suffix=".html")
        os.close(fd)
        out = Path(name)
        try:
            write_map_html(pairs, out)
            html = out.read_text(encoding="utf-8")
            self.assertTrue(html.startswith("<!doctype html>"))
            # No external CDN / src / href to non-local resources.
            self.assertNotIn("https://", html.split("</head>")[0])
            self.assertNotIn('src="http', html)
            self.assertNotIn('href="http', html)
            self.assertIn("<svg", html)
        finally:
            out.unlink(missing_ok=True)

    def test_includes_match_in_summary(self):
        pairs = [_pair("email", "email")]
        import os
        fd, name = tempfile.mkstemp(suffix=".html")
        os.close(fd)
        out = Path(name)
        try:
            write_map_html(pairs, out)
            html = out.read_text(encoding="utf-8")
            self.assertIn("MATCH", html)
            self.assertIn("bank_es", html)
            self.assertIn("email", html)
        finally:
            out.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()