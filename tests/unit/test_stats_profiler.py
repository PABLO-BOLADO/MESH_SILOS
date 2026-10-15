"""Unit tests for :mod:`mesh_silos.profilers.stats`."""

from __future__ import annotations

import unittest

from mesh_silos.core import CType, PII
from mesh_silos.profilers.stats import signature_from_values


class TestSignature(unittest.TestCase):

    def test_signature_builds_for_emails(self):
        sig = signature_from_values([
            "ana@example.org", "bruno@example.org", "carla@example.org",
            None, "", "diego@example.org",
        ])
        self.assertEqual(sig.n, 6)
        self.assertEqual(sig.n_null, 2)
        self.assertEqual(sig.ctype, CType.EMAIL)
        self.assertEqual(sig.pii, PII.MEDIUM)
        self.assertGreater(sig.n_uniq_estimate, 0)
        self.assertIn("≤4", sig.length_buckets)  # no samples will fall in 5-8+ for "a@b"

    def test_signature_handles_empty_input(self):
        sig = signature_from_values([])
        self.assertEqual(sig.n, 0)
        self.assertEqual(sig.n_null, 0)
        self.assertEqual(sig.ctype, CType.UNKNOWN)

    def test_signature_handles_all_null_input(self):
        sig = signature_from_values([None, None, None, None])
        self.assertEqual(sig.n, 4)
        self.assertEqual(sig.n_null, 4)
        self.assertEqual(sig.ctype, CType.UNKNOWN)

    def test_signature_serialisation_round_trip(self):
        sig = signature_from_values([
            "100.50", "200.75", "300.00", "400.25", "500.10",
        ])
        payload = sig.to_dict()
        self.assertEqual(payload["ctype"], sig.ctype.value)
        # Keys we expect.
        for k in ("n", "n_null", "length_buckets", "prefix_hist", "sample_values"):
            self.assertIn(k, payload)


if __name__ == "__main__":
    unittest.main()