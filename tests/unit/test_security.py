"""Unit tests for the security module (air-gap detection)."""

from __future__ import annotations

import unittest

from silos.security.air_gap import probe


class TestAirGapProbe(unittest.TestCase):
    """The probe must reject outbound connections even when the CLI
    guard is bypassed via ``Silos_ALLOW_NETWORK=1``."""

    def test_probe_blocks_outbound(self):
        report = probe()
        self.assertTrue(report.ok)
        self.assertTrue(report.blocked)


if __name__ == "__main__":
    unittest.main()