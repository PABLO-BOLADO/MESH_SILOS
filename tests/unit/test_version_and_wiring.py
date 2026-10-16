"""Regression tests for three defects the UI/backend integration hid.

All three made the product *look* fine while being wrong:

1. The frontend called `/api/...`, a prefix the backend never served.
   Every request 404'd, ``tryFetch`` swallowed it, and the UI rendered
   demo fixtures forever — so the UI had never actually talked to the
   backend, and the demo-data banner was permanently on.
2. ``mesh_silos.__version__`` said 0.1.0 while ``pyproject.toml`` said
   0.6.x, and ``GET /version`` reported the stale number to operators.
3. Counters were named ``..._total`` and the Prometheus writer appends
   ``_total`` itself, so ``/metrics`` exposed
   ``mesh_silos_http_requests_total_total``.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class TestVersionIsSingleSourced(unittest.TestCase):

    def test_pyproject_matches_silos_version(self):
        import mesh_silos
        toml = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        m = re.search(r'^version\s*=\s*"([^"]+)"', toml, re.M)
        self.assertIsNotNone(m, "no version key in pyproject.toml")
        self.assertEqual(
            mesh_silos.__version__, m.group(1),
            "mesh_silos.__version__ and pyproject.toml have drifted apart; "
            "GET /version would report a version that does not exist",
        )


class TestNoPhantomApiPrefix(unittest.TestCase):

    #: The monitoring contract. These stay at the root on purpose:
    #: Prometheus and a load balancer must not have to know a prefix.
    INFRASTRUCTURE = ("/healthz", "/healthz/deep", "/metrics",
                      "/version", "/air-gap")

    #: Every HTML page the built frontend serves.
    PAGES = ("/", "/silos", "/map", "/results", "/review",
             "/compliance", "/audit", "/artifacts", "/observability")

    def test_business_routes_live_under_api(self):
        src = (REPO / "mesh_silos" / "backend" / "app.py").read_text(encoding="utf-8")
        declared = set(re.findall(r'@app\.\w+\(\s*"([^"]+)"', src))
        for route in declared:
            self.assertTrue(
                route.startswith("/api/") or route in self.INFRASTRUCTURE,
                f"{route} is neither under /api nor part of the "
                f"infrastructure contract",
            )

    def test_no_business_route_can_shadow_a_page(self):
        """The regression that cost four product pages.

        ``GET /silos`` was both a JSON endpoint and an HTML page. The
        API route registered before the static mount, so Starlette
        matched it first and the page returned 401 — the page did not
        exist. Any page path must not also be a business route.
        """
        src = (REPO / "mesh_silos" / "backend" / "app.py").read_text(encoding="utf-8")
        declared = set(re.findall(r'@app\.\w+\(\s*"([^"]+)"', src))
        overlap = set(self.PAGES) & declared
        self.assertEqual(
            overlap, set(),
            f"these pages are shadowed by API routes: {sorted(overlap)}",
        )

    def test_frontend_points_at_the_api_prefix(self):
        src = (REPO / "frontend" / "lib" / "api.ts").read_text(
            encoding="utf-8")
        m = re.search(
            r'NEXT_PUBLIC_MESH_API_URL\)\s*\|\|\s*"([^"]*)"', src)
        self.assertIsNotNone(
            m, "could not find the BACKEND_BASE default in api.ts")
        self.assertEqual(
            m.group(1), "/api",
            "the frontend must call the API under /api, where the routes "
            "now live",
        )


class TestMetricNamesAreWellFormed(unittest.TestCase):

    def test_no_counter_name_already_ends_in_total(self):
        """The Prometheus writer appends _total; ours must not carry it."""
        src = (REPO / "mesh_silos" / "backend" / "observability.py").read_text(
            encoding="utf-8")
        offenders = re.findall(r'"(mesh_silos_[a-z_]+_total)"', src)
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
        from mesh_silos.backend.observability import Metrics
        m = Metrics()
        m.http_requests_total.inc(1, {
            "method": "GET", "path": "/x", "status": "200"})
        out = m.render()
        self.assertIn("mesh_silos_http_requests_total{", out)
        self.assertNotIn("_total_total", out)


if __name__ == "__main__":
    unittest.main()