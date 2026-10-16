"""Concurrency: the in-memory limiter and denylist under real contention.

§7 of docs/VERIFICATION_PLAN.md asked for the multi-threaded behaviour of
two in-memory structures to be *proved*, not asserted from reading a
``with self._lock`` line. Both are single-process by design (documented on
each), and both are guarded by a lock; the question a lock raises is
whether the guarded region is the whole *read-modify-write*. Reading the
code cannot answer that — only making the threads race can.

Each test starts N threads on a ``Barrier`` so they reach the guarded
region together, then asserts the invariant a lost update would break: the
limiter must admit *exactly* its limit, never one more. A non-atomic check
would let two threads both observe ``len < max`` and both append, so the
count is the falsifiable claim.

The denylist half does the opposite: it asserts the *absence* of
``RuntimeError: dictionary changed size during iteration`` while threads
revoke and prune concurrently, which is the failure a prune that mutated
the dict mid-iteration would raise.
"""

from __future__ import annotations

import threading
import time
import unittest

from mesh_silos.backend import auth
from mesh_silos.backend.app import RateLimiter

_THREADS = 32
_ROUNDS = 20


class TestRateLimiterContention(unittest.TestCase):

    @staticmethod
    def _limiter(*, total: int, failure: int, enabled: bool = True) -> RateLimiter:
        return RateLimiter(
            max_requests=lambda: total,
            window_seconds=lambda: 3600.0,  # fixed window: no rollover mid-test
            enabled=lambda: enabled,
            failure_max_requests=lambda: failure,
        )

    @staticmethod
    def _storm(
        limiter: RateLimiter,
        key: str,
        *,
        bucket: str = RateLimiter.TOTAL,
        threads: int = _THREADS,
    ) -> int:
        """Fire ``threads`` simultaneous ``check`` calls; return admissions."""
        barrier = threading.Barrier(threads)
        admitted: list[bool] = []
        guard = threading.Lock()

        def worker() -> None:
            barrier.wait()
            ok = limiter.check(key, bucket=bucket)
            with guard:
                admitted.append(ok)

        ts = [threading.Thread(target=worker) for _ in range(threads)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        return sum(1 for a in admitted if a)

    def test_admits_exactly_the_limit_under_contention(self):
        for _ in range(_ROUNDS):
            lim = self._limiter(total=5, failure=2)
            self.assertEqual(self._storm(lim, "1.2.3.4"), 5)
            # Rejected bookings consumed nothing: the window holds exactly
            # the admitted bookings, not one entry per attempt.
            self.assertEqual(len(lim._hits[(RateLimiter.TOTAL, "1.2.3.4")]), 5)

    def test_failure_bucket_is_independent_under_contention(self):
        for _ in range(_ROUNDS):
            lim = self._limiter(total=60, failure=3)
            self.assertEqual(
                self._storm(lim, "5.6.7.8", bucket=RateLimiter.FAILURE), 3
            )
            self.assertEqual(len(lim._hits[(RateLimiter.FAILURE, "5.6.7.8")]), 3)
            # The failure storm spent nothing from the total bucket.
            self.assertEqual(self._storm(lim, "5.6.7.8"), _THREADS)

    def test_disabled_limiter_admits_every_thread(self):
        lim = self._limiter(total=1, failure=1, enabled=False)
        self.assertEqual(self._storm(lim, "9.9.9.9"), _THREADS)

    def test_keys_do_not_bleed_into_each_other(self):
        lim = self._limiter(total=4, failure=1)
        for _ in range(_ROUNDS):
            lim.reset()
            counts = [self._storm(lim, f"10.0.0.{i}", threads=8) for i in range(8)]
            self.assertEqual(counts, [4] * 8)


class TestRevocationDenylistContention(unittest.TestCase):

    def test_concurrent_revoke_and_read_are_consistent(self):
        n = _THREADS
        stamp = time.time_ns()
        jtis = [f"concurrency-test-{i}-{stamp}" for i in range(n)]
        far = time.time() + 3600
        barrier = threading.Barrier(2 * n)
        errors: list[BaseException] = []
        guard = threading.Lock()

        def revoker(jti: str) -> None:
            try:
                barrier.wait()
                auth.revoke_jti(jti, far)
            except BaseException as exc:  # noqa: BLE001 - catching *any* is the point
                with guard:
                    errors.append(exc)

        def reader() -> None:
            try:
                barrier.wait()
                auth.is_jti_revoked(f"concurrency-test-missing-{stamp}")
            except BaseException as exc:  # noqa: BLE001
                with guard:
                    errors.append(exc)

        ts = [threading.Thread(target=revoker, args=(j,)) for j in jtis]
        ts += [threading.Thread(target=reader) for _ in range(n)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()

        self.assertEqual(errors, [])
        for j in jtis:
            self.assertTrue(auth.is_jti_revoked(j))

    def test_pruning_an_expired_entry_is_race_free(self):
        # Every thread revokes *already-expired* ids and reads at once. A
        # prune that deleted while iterating the dict would raise
        # ``RuntimeError: dictionary changed size during iteration`` here.
        barrier = threading.Barrier(_THREADS)
        errors: list[BaseException] = []
        guard = threading.Lock()
        past = time.time() - 10

        def worker(i: int) -> None:
            try:
                barrier.wait()
                auth.revoke_jti(f"expired-{i}-{time.time_ns()}", past)
                auth.is_jti_revoked(f"expired-missing-{i}-{time.time_ns()}")
            except BaseException as exc:  # noqa: BLE001
                with guard:
                    errors.append(exc)

        ts = [threading.Thread(target=worker, args=(i,)) for i in range(_THREADS)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
