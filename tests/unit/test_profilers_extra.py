"""Tests for the reservoir sampler, streaming profiler, and signature cache."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from silos_mesh.core import CType, PII
from silos_mesh.profilers.cache import SignatureCache
from silos_mesh.profilers.reservoir import ColumnStats, Reservoir
from silos_mesh.profilers.streaming import signature_from_iterable


class TestReservoir(unittest.TestCase):

    def test_under_capacity(self):
        r = Reservoir(capacity=10)
        for i in range(5):
            r.feed(i)
        self.assertEqual(r.size, 5)
        self.assertEqual(r.seen, 5)

    def test_at_capacity(self):
        r = Reservoir(capacity=4, seed=42)
        for i in range(10):
            r.feed(i)
        self.assertEqual(r.size, 4)
        self.assertEqual(r.seen, 10)

    def test_extend(self):
        r = Reservoir(capacity=8)
        r.extend(range(20))
        self.assertEqual(r.size, 8)
        self.assertEqual(r.seen, 20)

    def test_content_hash_deterministic(self):
        r1 = Reservoir(capacity=4, seed=1)
        r2 = Reservoir(capacity=4, seed=1)
        for i in range(4):
            r1.feed(i)
            r2.feed(i)
        self.assertEqual(r1.content_hash(), r2.content_hash())

    def test_content_hash_changes_with_input(self):
        r1 = Reservoir(capacity=4, seed=1)
        r2 = Reservoir(capacity=4, seed=1)
        r1.feed("a")
        r2.feed("b")
        self.assertNotEqual(r1.content_hash(), r2.content_hash())


class TestColumnStats(unittest.TestCase):

    def test_welford_basic(self):
        s = ColumnStats()
        for v in [1.0, 2.0, 3.0, 4.0, 5.0]:
            s.update(v)
        self.assertEqual(s.n, 5)
        self.assertAlmostEqual(s.mean, 3.0)
        self.assertAlmostEqual(s.min, 1.0)
        self.assertAlmostEqual(s.max, 5.0)

    def test_to_dict(self):
        s = ColumnStats()
        s.update(1.0); s.update(2.0); s.update(3.0)
        d = s.to_dict()
        for k in ("n", "min", "max", "mean", "stddev"):
            self.assertIn(k, d)


class TestSignatureCache(unittest.TestCase):

    def test_lookup_miss(self):
        with tempfile.TemporaryDirectory() as d:
            cache = SignatureCache(Path(d) / "sig.sqlite")
            sig = cache.lookup("a", "t", "x", 0, "deadbeef")
            self.assertIsNone(sig)
            cache.close()

    def test_store_and_lookup(self):
        with tempfile.TemporaryDirectory() as d:
            cache = SignatureCache(Path(d) / "sig.sqlite")
            from silos_mesh.core import DistSignature
            sig = DistSignature(n=10, n_null=0, n_uniq_estimate=5, lang=None,
                                pii=PII.MEDIUM, ctype=CType.EMAIL)
            cache.store("a", "t", "email", 1, "abc", sig)
            out = cache.lookup("a", "t", "email", 1, "abc")
            self.assertIsNotNone(out)
            self.assertEqual(out.ctype, CType.EMAIL)
            self.assertEqual(out.pii, PII.MEDIUM)
            cache.close()

    def test_wipe(self):
        with tempfile.TemporaryDirectory() as d:
            cache = SignatureCache(Path(d) / "sig.sqlite")
            from silos_mesh.core import DistSignature
            sig = DistSignature(n=1, n_null=0, n_uniq_estimate=1, lang=None,
                                pii=PII.NONE, ctype=CType.UNKNOWN)
            cache.store("a", "t", "x", 1, "x", sig)
            cache.wipe()
            stats = cache.stats()
            self.assertEqual(stats["rows"], 0)
            cache.close()

    def test_fingerprint_file(self):
        fd, name = tempfile.mkstemp(suffix=".txt")
        os.close(fd)
        Path(name).write_bytes(b"hello world")
        mtime, sha = SignatureCache.fingerprint_file(Path(name))
        self.assertGreater(mtime, 0)
        self.assertEqual(len(sha), 64)
        Path(name).unlink(missing_ok=True)


class TestStreaming(unittest.TestCase):

    def test_signature_from_emails(self):
        values = iter([f"u{i}@example.com" for i in range(100)])
        sig = signature_from_iterable(values, reservoir_size=32)
        self.assertEqual(sig.ctype, CType.EMAIL)
        self.assertEqual(sig.n, 100)
        self.assertEqual(sig.n_null, 0)

    def test_signature_with_nulls(self):
        # 5 elements × 20 = 100; 2 None + 1 "" = 3 nulls/group → 60 nulls total.
        values = iter(["a@b.com", None, "", "c@d.com", None] * 20)
        sig = signature_from_iterable(values)
        self.assertEqual(sig.n, 100)
        self.assertEqual(sig.n_null, 60)
        self.assertEqual(sig.ctype, CType.EMAIL)

    def test_signature_unknown(self):
        values = iter(["@@!!", "$$$", "###"])
        sig = signature_from_iterable(values, reservoir_size=8)
        self.assertEqual(sig.ctype, CType.UNKNOWN)

    def test_signature_amount(self):
        values = iter(["1.50", "2.75", "100.00", "3.14", "9.99"])
        sig = signature_from_iterable(values)
        self.assertEqual(sig.ctype, CType.AMOUNT)


if __name__ == "__main__":
    unittest.main()