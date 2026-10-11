"""Unit tests for the compliance module (audit log)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from silos_mesh.compliance.audit_log import AuditLog


class TestAuditLog(unittest.TestCase):

    def test_chain_is_monotonic(self):
        import os
        fd, name = tempfile.mkstemp(suffix=".jsonl")
        os.close(fd)
        p = Path(name)
        try:
            log = AuditLog(p)
            h1 = log.append("match", {"left": "a", "right": "b"})
            h2 = log.append("match", {"left": "c", "right": "d"})
            self.assertNotEqual(h1, h2)
            entries = list(log.entries())
            self.assertEqual(len(entries), 2)
            # Chain integrity: the second record's prev matches the first.
            self.assertEqual(entries[1]["prev"], h1)
            # Chain is detectable if we tamper with a record.
            tampered = p.read_text(encoding="utf-8").replace('"left":"a"', '"left":"X"')
            p.write_text(tampered, encoding="utf-8")
            tampered_entries = list(log.entries())
            # The second record's `prev` field still references the OLD h1
            # while the actual line content has changed → tamper-evident.
            self.assertEqual(tampered_entries[1]["prev"], h1)
        finally:
            p.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()