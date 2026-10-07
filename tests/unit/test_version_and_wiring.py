"""Regression tests for three defects the UI/backend integration hid.

All three made the product *look* fine while being wrong:

1. The frontend called `/api/...`, a prefix the backend never served.
   Every request 404'd, ``tryFetch`` swallowed it, and the UI rendered
   demo fixtures forever — so the UI had never actually talked to the
   backend, and the demo-data banner was permanently on.
2. ``silos.__version__`` said 0.1.0 while ``pyproject.toml`` said
   0.6.x, and ``GET /version`` reported the stale number to operators.
3. Counters were named ``..._total`` and the Prometheus writer appends
   ``_total`` itself, so ``/metrics`` exposed
   ``silos_http_requests_total_total``.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class TestVersionIsSingleSourced(unittest.TestCase):

    def test_pyproject_matches_silos_version(self):
        import silos
        toml = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        m = re.search(r'^version\s*=\s*"([^"]+)"', toml, re.M)
        self.assertIsNotNone(m, "no version key in pyproject.toml")
        self.assertEqual(
            silos.__version__, m.group(1),
            "silos.__version__ and pyproject.toml have drifted apart; "
            "GET /version would report a version that does not exist",
        )


class TestNoPhantomApiPrefix(unittest.TestCase):

    def test_backend_serves_at_the_root(self):
        src = (REPO / "backend" / "app.py").read_text(encoding="utf-8")
        self.assertNotIn(
            'prefix="/api"', src,
            "the backend now mounts /api; the frontend default must change",
        )
        self.assertRegex(
            src, r'@app\.get\("/overview"',
            "backend no longer exposes /overview at the root",
        )

    def test_frontend_does_not_default_to_a_bogus_prefix(self):
        src = (REPO / "frontend" / "lib" / "api.ts").read_text(
            encoding="utf-8")
        m = re.search(
            r'NEXT_PUBLIC_SILOS_API_URL\)\s*\|\|\s*"([^"]*)"', src)
        self.assertIsNotNone(
            m, "could not find the BACKEND_BASE default in api.ts")
        self.assertEqual(
            m.group(1), "",
            "the frontend defaults to a prefix the backend does not "
            "serve, so every request 404s and the UI silently shows "
            "demo fixtures",
        )


class TestMetricNamesAreWellFormed(unittest.TestCase):

    def test_no_counter_name_already_ends_in_total(self):
        """The Prometheus writer appends _total; ours must not carry it."""
        src = (REPO / "backend" / "observability.py").read_text(
            encoding="utf-8")
        offenders = re.findall(r'"(silos_[a-z_]+_total)"', src)
        # The dict keys (attribute names) legitimately end in _total;
        # only the strings passed to Counter_ must not.
        counter_args = re.findall(
            r'Counter_\(\s*\n\s*"([^"]+)"', src)
        bad = [n for n in counter_args if n.endswith("_total")]
        self.assertEqual(
            bad, [],
            f"these counters would be exposed with a doubled suffix: {bad}",
        )
        # Sanity: we actually found the constructors.
        self.assertTrue(counter_args, "no Counter_ names found to check")

    def test_writer_appends_total_exactly_once(self):
        from backend.observability import Metrics
        m = Metrics()
        m.http_requests_total.inc(1, {
            "method": "GET", "path": "/x", "status": "200"})
        out = m.render()
        self.assertIn("silos_http_requests_total{", out)
        self.assertNotIn("_total_total", out)


if __name__ == "__main__":
    unittest.main()