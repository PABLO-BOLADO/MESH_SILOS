"""Tests for the backend observability primitives."""
from __future__ import annotations

import unittest

from mesh_silos.backend.observability import Counter_, Histogram, Metrics


class TestCounter(unittest.TestCase):

    def test_inc_increments(self):
        c = Counter_("foo", "test counter", ("label",))
        c.inc(1, {"label": "x"})
        c.inc(2, {"label": "y"})
        c.inc(0.5, {"label": "x"})
        out = list(c.render())
        self.assertIn('foo_total{label="x"} 2', "\n".join(out))
        self.assertIn('foo_total{label="y"} 2', "\n".join(out))


class TestHistogram(unittest.TestCase):

    def test_observe_buckets(self):
        h = Histogram("lat", "test latency", ("path",), buckets=(0.1, 1.0))
        h.observe(0.05, {"path": "/x"})
        h.observe(0.5, {"path": "/x"})
        h.observe(5.0, {"path": "/x"})
        out = "\n".join(h.render())
        # All three observations fall into the +Inf bucket.
        self.assertIn('lat_count{path="/x"} 3', out)
        # Cumulative: bucket le=1.0 includes the 0.05 and 0.5 observations.
        # The render format puts declared labels first then le.
        self.assertIn('lat_bucket{path="/x",le="0.1"} 1', out)
        self.assertIn('lat_bucket{path="/x",le="1.0"} 2', out)
        self.assertIn('lat_bucket{path="/x",le="inf"} 3', out)


class TestMetricsRender(unittest.TestCase):

    def test_full_render(self):
        m = Metrics()
        m.http_requests_total.inc(1, {"method": "GET", "path": "/", "status": "200"})
        m.http_request_duration_seconds.observe(0.1, {"method": "GET", "path": "/"})
        out = m.render()
        self.assertIn("mesh_silos_http_requests_total", out)
        self.assertIn("mesh_silos_http_request_duration_seconds", out)
        self.assertIn('status="200"', out)


if __name__ == "__main__":
    unittest.main()