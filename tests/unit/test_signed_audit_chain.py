"""The signed audit chain must be verifiable and tamper-evident.

v0.7.1 regression. Two real defects:

1. ``_load_prev_hash`` (inherited from AuditLog) hashes the last
   *physical line* of the file. A signed entry occupies two lines plus a
   blank separator, so on reopen it hashed the signature hex alone
   while ``verify()`` hashes json + "\\n" + sig. The recipes disagreed,
   so the first append after reopening produced a chain that could
   never verify — and a False here is what the ENS integrity control
   reports, which is how this surfaced.

2. ``verify()`` returns ``(ok, count)``. Callers written as
   ``if not log.verify():`` pass a non-empty tuple, which is always
   truthy — so a broken chain reads as intact.

The second is easy to reintroduce silently, so the tamper checks
below read the first element explicitly.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from silos_mesh.compliance.signed_audit_log import SignedAuditLog


class TestSignedAuditChain(unittest.TestCase):

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.path = Path(self._td.name) / "audit.jsonl"

    def tearDown(self) -> None:
        self._td.cleanup()

    def _fill(self, n: int) -> str:
        log = SignedAuditLog(self.path)
        for i in range(n):
            log.append("promotion", {"i": i})
        return self.path.read_text(encoding="utf-8")

    def _ok(self, path: Path) -> bool:
        # verify() returns a tuple; a bare `if not verify()` is a bug.
        ok, _ = SignedAuditLog(path).verify()
        return ok

    def test_fresh_log_verifies(self):
        log = SignedAuditLog(self.path)
        for i in range(5):
            log.append("promotion", {"i": i})
        ok, n = log.verify()
        self.assertTrue(ok)
        self.assertEqual(n, 5)

    def test_reopened_log_verifies(self):
        self._fill(5)
        ok, n = SignedAuditLog(self.path).verify()
        self.assertTrue(ok, "a log reopened on disk must still verify")
        self.assertEqual(n, 5)

    def test_append_after_reopen_verifies(self):
        self._fill(5)
        log = SignedAuditLog(self.path)
        log.append("promotion", {"i": 5})
        ok, n = SignedAuditLog(self.path).verify()
        self.assertTrue(ok)
        self.assertEqual(n, 6)

    def test_many_reopen_cycles_verify(self):
        log = SignedAuditLog(self.path)
        for i in range(10):
            log.append("promotion", {"i": i})
            log = SignedAuditLog(self.path)   # reopen each time
        ok, n = log.verify()
        self.assertTrue(ok)
        self.assertEqual(n, 10)

    def test_edited_payload_is_detected(self):
        text = self._fill(5)
        self.assertIn('"i":3', text)
        bad = Path(self._td.name) / "bad.jsonl"
        bad.write_text(text.replace('"i":3', '"i":99'), encoding="utf-8")
        self.assertFalse(self._ok(bad),
                         "an edited payload must not verify")

    def test_hole_in_the_chain_is_detected(self):
        text = self._fill(6)
        blocks = [b for b in text.split("\n\n") if b.strip()]
        holed = Path(self._td.name) / "holed.jsonl"
        holed.write_text("\n\n".join(blocks[:2] + blocks[4:]) + "\n\n",
                         encoding="utf-8")
        self.assertFalse(self._ok(holed),
                         "removing an entry must break the chain")

    def test_truncated_prefix_is_not_reported_as_tampering(self):
        """A prefix of a valid chain verifies — that is what a chain is.

        Documented here so nobody later "fixes" it into a false alarm:
        detection is of *modification*, and a shorter prefix carries no
        evidence of it.
        """
        text = self._fill(6)
        blocks = [b for b in text.split("\n\n") if b.strip()]
        cut = Path(self._td.name) / "cut.jsonl"
        cut.write_text("\n\n".join(blocks[:3]) + "\n\n", encoding="utf-8")
        self.assertTrue(self._ok(cut))

    def test_verify_returns_a_tuple_not_a_bool(self):
        """Guard against the `if not log.verify()` trap."""
        self._fill(2)
        result = SignedAuditLog(self.path).verify()
        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 2)
        self.assertIsInstance(result[0], bool)
        self.assertIsInstance(result[1], int)


if __name__ == "__main__":
    unittest.main()