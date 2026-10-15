"""The profile cache has to actually work.

It never did. `SignatureCache` opened its connection without
`check_same_thread=False`, so every call from the orchestrator's
`ThreadPoolExecutor` raised `ProgrammingError: SQLite objects created in a
thread can only be used in that same thread` -- and two
`except Exception: pass` blocks around the cache calls swallowed it. The
cache wrote **zero rows and read zero rows**, from the day it was
introduced, while the DPIA listed `signature_cache` among the verified
controls.

These tests exercise the exact path that was broken: a real call from a
worker thread, asserting rows land on disk. An assertion on
`SignatureCache` alone would have passed throughout, because the class
works perfectly when called from the thread that created it.

The cache stays opt-in (`cache_path` defaults to `None`) -- it is not
enabled by default, because it re-hashes every file on every lookup and
measured slower than simply profiling at this data size.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from mesh_silos.profilers.cache import SignatureCache


def _sig(*, n: int, n_uniq: int):
    from mesh_silos.core import CType, DistSignature, PII

    return DistSignature(
        n=n, n_null=0, n_uniq_estimate=n_uniq, lang=None, pii=PII.NONE, ctype=CType.NIF_ES
    )


def _rows(db: Path) -> int:
    if not db.exists():
        return 0
    # NOT `with sqlite3.connect(...)`: that is a *transaction* context
    # manager, it does not close the connection, and the leaked handle
    # makes Windows refuse to delete the temp directory in tearDown.
    con = sqlite3.connect(db)
    try:
        return con.execute("SELECT COUNT(*) FROM signatures").fetchone()[0]
    finally:
        con.close()


class TestSignatureCacheActuallyCaches(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="mesh_silos_cache_")
        self.db = Path(self.tmp.name) / "sig.sqlite"
        self._open: list[SignatureCache] = []

    def tearDown(self):
        # The connection must be closed before the directory can be
        # removed on Windows; a leaked handle here fails the teardown
        # rather than the test that caused it.
        for cache in self._open:
            try:
                cache.close()
            except Exception:
                pass
        self.tmp.cleanup()

    def _cache(self) -> SignatureCache:
        cache = SignatureCache(self.db)
        self._open.append(cache)
        return cache

    def test_store_and_lookup_from_another_thread(self):
        """The exact failure: a call from a worker thread."""
        cache = self._cache()
        sig = _sig(n=100, n_uniq=90)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda i: cache.store("s", "a", f"c{i}", 1, f"h{i}", sig), range(8)))
            hits = list(pool.map(lambda i: cache.lookup("s", "a", f"c{i}", 1, f"h{i}"), range(8)))

        found = [h for h in hits if h is not None]
        self.assertEqual(len(found), 8, msg=f"only {len(found)}/8 cross-thread lookups hit")
        self.assertEqual(_rows(self.db), 8, msg="no rows reached disk")

    def test_a_healthy_cache_records_no_failures(self):
        cache = self._cache()
        cache.store("s", "a", "c", 1, "h", _sig(n=5, n_uniq=5))
        self.assertIsNotNone(cache.lookup("s", "a", "c", 1, "h"))
        self.assertEqual(cache.failures, {}, msg="a working cache must report nothing")

    def test_a_changed_file_misses_rather_than_returning_stale_data(self):
        """The (mtime, sha256) key is the point of the cache."""
        cache = self._cache()
        cache.store("s", "a", "c", 100, "sha-A", _sig(n=10, n_uniq=10))
        self.assertIsNotNone(cache.lookup("s", "a", "c", 100, "sha-A"))
        self.assertIsNone(
            cache.lookup("s", "a", "c", 200, "sha-B"),
            msg="stale hit after the file changed",
        )


class TestCacheFailureIsNotSilent(unittest.TestCase):
    """A cache that cannot function must say so, and must not crash a weave."""

    def test_a_raising_cache_is_counted_not_swallowed(self):
        """``except Exception: pass`` is how this looked healthy for years."""
        from mesh_silos.matching import orchestrator

        class ExplodingCache:
            silo_name = "s"

            def __init__(self):
                self.failures: dict[str, int] = {}

            @staticmethod
            def fingerprint_file(p):  # noqa: ARG004
                return 1, "deadbeef"

            def lookup(self, *a, **k):
                raise sqlite3.ProgrammingError("SQLite objects created in a thread...")

            def store(self, *a, **k):
                raise sqlite3.ProgrammingError("SQLite objects created in a thread...")

            def note_failure(self, op, exc):
                self.failures[op] = self.failures.get(op, 0) + 1

            def close(self):
                pass

        cache = ExplodingCache()
        cfg = orchestrator.OrchestratorConfig(use_cache=True, cache_path=Path("unused"))

        with tempfile.TemporaryDirectory() as td:
            # The file must EXIST: _profile_meta skips the cache entirely
            # when asset.location does not resolve, so a missing path would
            # make this test pass without the cache being called once.
            target = Path(td) / "x.csv"
            target.write_text("c\n1\n2\n", encoding="utf-8")
            # A real SiloAsset, not a duck-typed stand-in: ``_profile_meta``
            # reads ``asset.qualified_name`` (schema-aware cache key), and a
            # fake that omits it turns a protocol change into a mystery here
            # instead of a clear failure in the connector.
            from mesh_silos.connectors.base import SiloAsset

            asset = SiloAsset(
                silo="s", name="a", kind="csv", columns=("c",), location=str(target)
            )
            con = type("C", (), {"silo_name": "s", "values": lambda self, a, c, **kw: iter(["v1", "v2"])})()

            meta = orchestrator._profile_meta(con, asset, "c", cache, cfg)

        self.assertIsNotNone(meta.signature, msg="a broken cache must not break the weave")
        self.assertEqual(
            cache.failures,
            {"lookup": 1, "store": 1},
            msg=f"the failure was swallowed again; failures={cache.failures}",
        )


if __name__ == "__main__":
    unittest.main()