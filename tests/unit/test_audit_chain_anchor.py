"""A re-signed audit chain must not verify against a trust anchor.

The defect this exists for
--------------------------
`SignedAuditLog.verify()` used to read ``record["pub"]`` out of the very
record it was verifying. That makes the check self-referential: it asks
"is this record signed by whoever signed it?", which is always true.

An independent security audit took a three-entry chain, flipped every
decision from ``accept`` to ``REJECT``, **re-signed all three entries
with a fresh attacker-generated Ed25519 key**, wrote that key into
``pub``, and got ``verify() -> (True, 3)``. Pinning
`$MESH_AUDIT_PRIVATE_KEY_PEM` did not help, because nothing compared
against the pinned key.

That matters because `mesh_silos/compliance/generators.py` publishes the
result as an ENS integrity control. The artefact's central "custody
verified" claim was therefore false.

What is tested here
-------------------
1. The forgery above, reproduced, and rejected once an anchor is
   supplied. This is the regression test for the fix.
2. With no anchor, the chain still verifies -- and `is_anchored()` says
   so, so a report cannot mistake consistency for custody.
3. A byte flip without re-signing is still caught with no anchor at all.
   That check was always real; it should not be lost while fixing the
   one that was not.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from mesh_silos.compliance.signed_audit_log import SignedAuditLog, _iter_entries


def _forge(entries: list[tuple[str, str]], *, decisions: list[str]) -> str:
    """Re-sign ``entries`` with an attacker key and rewrite the decisions.

    Byte-for-byte what the audit did. Returns the forged file text.
    """
    attacker = Ed25519PrivateKey.generate()
    pub_hex = (
        attacker.public_key()
        .public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        .hex()
    )

    import hashlib

    out: list[str] = []
    prev = "0" * 64
    for (json_part, _old_sig), decision in zip(entries, decisions):
        record = json.loads(json_part)
        record["payload"] = {**record.get("payload", {}), "decision": decision}
        record["prev"] = prev
        record["pub"] = pub_hex
        new_json = json.dumps(record, sort_keys=True, separators=(",", ":"))
        sig = attacker.sign(new_json.encode("utf-8")).hex()
        # The writer separates entries with a BLANK line; joining with a
        # single newline produces a file `_iter_entries` cannot read, so
        # the forgery "fails" for a structural reason and proves nothing.
        out.append(new_json + "\n" + sig)
        prev = hashlib.sha256((new_json + "\n" + sig).encode("utf-8")).hexdigest()
    return "\n\n".join(out) + "\n\n"


class TestForgedChainIsRejectedByAnAnchor(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mesh_silos_forge_")
        self.root = Path(self._tmp.name)
        os.environ.pop("MESH_AUDIT_PUBLIC_KEY_HEX", None)

    def tearDown(self):
        os.environ.pop("MESH_AUDIT_PUBLIC_KEY_HEX", None)
        self._tmp.cleanup()

    def _write_honest_chain(self, name: str = "audit.jsonl", n: int = 3) -> tuple[Path, str]:
        path = self.root / name
        log = SignedAuditLog(path)
        for i in range(n):
            log.append("promotion", {"pair": f"p{i}", "decision": "accept"})
        return path, log.public_key_hex

    def test_the_audit_forgery_reproduces_and_is_now_rejected(self):
        path, honest_pub = self._write_honest_chain()
        forged = self.root / "forged.jsonl"
        forged.write_text(
            _forge(list(_iter_entries(path.read_text(encoding="utf-8"))), decisions=["REJECT"] * 3),
            encoding="utf-8",
        )

        # Without an anchor the forged chain still verifies: that is the
        # defect, kept visible so it cannot be reintroduced silently.
        self.assertEqual(
            SignedAuditLog(forged).verify(),
            (True, 3),
            msg="if this now fails without an anchor the check changed shape; "
            "re-read the docstring before adjusting anything",
        )

        # With the honest public key as the anchor, it must not.
        ok, n = SignedAuditLog(forged).verify(expected_pub=honest_pub)
        self.assertFalse(ok, msg="a chain signed by a foreign key passed the anchor")
        self.assertEqual(n, 1, msg="it should fail at the first foreign entry")

        # And the honest chain still verifies against its own key.
        self.assertEqual(SignedAuditLog(path).verify(expected_pub=honest_pub), (True, 3))

    def test_a_flip_without_resigning_is_still_caught_without_any_anchor(self):
        """The integrity check that was always real must not be lost."""
        path, _pub = self._write_honest_chain(name="flip.jsonl")
        text = path.read_text(encoding="utf-8")
        forged = text.replace('"decision":"accept"', '"decision":""REJECT"', 1)
        if forged == text:
            forged = text.replace("accept", "REJECT", 1)
        p = self.root / "flipped.jsonl"
        p.write_text(forged, encoding="utf-8")
        ok, _n = SignedAuditLog(p).verify()
        self.assertFalse(ok, msg="a byte flip with no re-sign passed verification")

    def test_is_anchored_reports_the_truth(self):
        path, _pub = self._write_honest_chain(name="anchor.jsonl")
        log = SignedAuditLog(path)
        self.assertFalse(log.is_anchored(), "no key configured, so there is no anchor")
        os.environ["MESH_AUDIT_PUBLIC_KEY_HEX"] = _pub
        self.assertTrue(log.is_anchored())

    def test_the_env_anchor_is_usable_end_to_end(self):
        path, pub = self._write_honest_chain(name="env.jsonl")
        os.environ["MESH_AUDIT_PUBLIC_KEY_HEX"] = pub
        self.assertEqual(SignedAuditLog(path).verify(expected_pub=pub), (True, 3))

        forged = self.root / "env_forged.jsonl"
        forged.write_text(
            _forge(list(_iter_entries(path.read_text(encoding="utf-8"))), decisions=["REJECT"] * 3),
            encoding="utf-8",
        )
        self.assertFalse(SignedAuditLog(forged).verify(expected_pub=pub)[0])


if __name__ == "__main__":
    unittest.main()