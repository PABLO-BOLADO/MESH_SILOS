"""Tests for the Ed25519-signed audit log."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from mesh_silos.compliance.signed_audit_log import SignedAuditLog


class TestSignedAudit(unittest.TestCase):

    def test_sign_and_verify_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            log = SignedAuditLog(Path(d) / "audit.jsonl")
            h1 = log.append("match", {"left": "a", "right": "b"})
            h2 = log.append("job.end", {"job_id": "j-1"})
            self.assertNotEqual(h1, h2)
            ok, n = log.verify()
            self.assertTrue(ok)
            self.assertEqual(n, 2)

    def test_tamper_detected(self):
        with tempfile.TemporaryDirectory() as d:
            log = SignedAuditLog(Path(d) / "audit.jsonl")
            log.append("match", {"left": "a", "right": "b"})
            # Tamper: rewrite the payload field of the first line.
            text = log._path.read_text(encoding="utf-8")
            tampered = text.replace('"left":"a"', '"left":"X"', 1)
            self.assertNotEqual(text, tampered)
            log._path.write_text(tampered, encoding="utf-8")
            ok, _ = log.verify()
            self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()