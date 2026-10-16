"""The API audit-chain verification is cached, and invalidated when it must be.

`/api/compliance` verified the whole Ed25519 chain on every request. Measured
at the time: 1 202 entries, 132.6 ms to produce a 0.4 KB body, and the cost is
linear in the log — an unbounded-work endpoint that reads as constant-work.

Caching it is only safe if the invalidation is right, so both directions are
asserted here: the verification must **not** run again while the chain is
unchanged, and it **must** run again after an append, a same-size rewrite and an
anchor change. A cache that outlives a tamper is a security defect, not a bug.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

pytest.importorskip("fastapi", reason="fastapi not installed")
pytest.importorskip("httpx", reason="httpx not installed")

import mesh_silos.backend.app as app_mod  # noqa: E402

_ENV_KEYS = ("MESH_API_AUDIT_LOG", "MESH_AUDIT_PUBLIC_KEY_HEX")


class _VerifyingLog:
    """The real log, with ``verify`` counted and everything else delegated.

    Delegation matters: a second ``SignedAuditLog`` on the same file in the same
    process signs with a *different* generated key when no PEM is configured, so
    appends have to go through the one object the chain already belongs to.
    """

    def __init__(self, inner) -> None:
        self._inner = inner
        self.verify_calls = 0

    def verify(self, *args, **kwargs):
        self.verify_calls += 1
        return self._inner.verify(*args, **kwargs)

    def append(self, *args, **kwargs):
        return self._inner.append(*args, **kwargs)

    def is_anchored(self) -> bool:
        return self._inner.is_anchored()


class _Case(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mesh_silos_verify_cache_")
        self.root = Path(self._tmp.name)
        self.log_path = self.root / "api-audit.jsonl"
        self._saved = {k: os.environ.get(k) for k in _ENV_KEYS}
        os.environ["MESH_API_AUDIT_LOG"] = str(self.log_path)
        os.environ.pop("MESH_AUDIT_PUBLIC_KEY_HEX", None)

        # Reset the module's per-path caches so this test owns its own chain.
        app_mod._api_signed_log = None
        app_mod._api_signed_log_path = None
        app_mod._verify_cache.clear()

        real = app_mod._signed_api_log()
        for i in range(3):
            real.append("test.decision", {"i": i})
        self.spy = _VerifyingLog(real)
        self._patch = mock.patch.object(app_mod, "_signed_api_log", lambda: self.spy)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        app_mod._verify_cache.clear()
        app_mod._api_signed_log = None
        app_mod._api_signed_log_path = None
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()


class TestAnUnchangedChainIsNotReverified(_Case):

    def test_the_second_call_reuses_the_first_result(self):
        first = app_mod._verify_api_signed_log()
        second = app_mod._verify_api_signed_log()
        self.assertEqual(first, second)
        self.assertEqual(
            self.spy.verify_calls, 1,
            msg="the chain was verified more than once for an unchanged file",
        )

    def test_the_cached_answer_still_carries_the_entry_count(self):
        """Honesty: caching must not cost the reader the numbers beside the flag.

        ``audit_log_signed_entries`` is published next to ``audit_log_signed``
        precisely so a reader can tell "internally consistent" from "anchored
        custody". A cached boolean with a stale count would undo that.
        """
        ok, entries, anchored = app_mod._verify_api_signed_log()
        self.assertTrue(ok)
        self.assertEqual(entries, 3)
        self.assertFalse(anchored)
        # And again, through the cache.
        self.assertEqual(app_mod._verify_api_signed_log(), (ok, entries, anchored))


class TestAChangedChainIsReverified(_Case):

    def test_an_append_forces_reverification(self):
        app_mod._verify_api_signed_log()
        self.spy.append("test.decision", {"i": 3})
        ok, entries, _anchored = app_mod._verify_api_signed_log()
        self.assertEqual(self.spy.verify_calls, 2, "an appended chain was not re-verified")
        self.assertTrue(ok)
        self.assertEqual(entries, 4)

    def test_a_same_size_rewrite_forces_reverification(self):
        """The case a size-only key would miss.

        The file is rewritten to a different, same-length content and its mtime
        is moved forward explicitly, because two writes inside one filesystem
        timestamp tick are not distinguishable and a test that depended on the
        clock's resolution would flake rather than fail.
        """
        app_mod._verify_api_signed_log()
        original = self.log_path.read_bytes()
        tampered = original.replace(b"test.decision", b"test.decisio0", 1)
        self.assertEqual(len(tampered), len(original), "the rewrite changed the size")
        self.log_path.write_bytes(tampered)
        stat = self.log_path.stat()
        os.utime(self.log_path, ns=(stat.st_atime_ns + 1_000_000_000,
                                   stat.st_mtime_ns + 1_000_000_000))
        app_mod._verify_api_signed_log()
        self.assertEqual(
            self.spy.verify_calls, 2,
            msg="a same-size rewrite did not invalidate the cached verification",
        )

    def test_a_different_anchor_forces_reverification(self):
        app_mod._verify_api_signed_log()
        os.environ["MESH_AUDIT_PUBLIC_KEY_HEX"] = "ab" * 32
        ok, entries, anchored = app_mod._verify_api_signed_log()
        self.assertEqual(
            self.spy.verify_calls, 2,
            msg="changing the trust anchor reused a result verified without it",
        )
        self.assertTrue(anchored)
        self.assertFalse(ok, "a chain not signed by the configured anchor verified")
        # Verification stops at the first entry whose key does not match the
        # anchor, so the reported count is a prefix and not the chain length.
        # Asserted rather than assumed: a wrong anchor must never come back with
        # the *full* entry count, which would read as a verified chain.
        self.assertLess(
            entries, 3,
            msg="a mismatched anchor reported the whole chain as verified",
        )

    def test_the_cache_holds_only_the_current_state(self):
        """A per-request cache must not be a leak of its own."""
        app_mod._verify_api_signed_log()
        self.spy.append("test.decision", {"i": 3})
        app_mod._verify_api_signed_log()
        self.assertLessEqual(
            len(app_mod._verify_cache), 1,
            msg="the verification cache accumulated one entry per chain state",
        )


class TestAMissingChain(_Case):

    def test_a_missing_log_reports_not_verified(self):
        os.environ["MESH_API_AUDIT_LOG"] = str(self.root / "absent.jsonl")
        app_mod._api_signed_log = None
        app_mod._api_signed_log_path = None
        app_mod._verify_cache.clear()
        self.assertEqual(app_mod._verify_api_signed_log(), (False, 0, False))
        # Not cached, so the file appearing is noticed on the next call.
        os.environ["MESH_API_AUDIT_LOG"] = str(self.log_path)
        self.assertEqual(app_mod._verify_api_signed_log()[1], 3)


if __name__ == "__main__":
    unittest.main()
