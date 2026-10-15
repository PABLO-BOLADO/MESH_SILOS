"""Tests for the connector resilience primitives."""
from __future__ import annotations

import time
import unittest

from mesh_silos.connectors.resilience import (
    SchemaError, TimeoutError_, validate_columns, with_retry, with_timeout,
)


class TestWithTimeout(unittest.TestCase):

    def test_returns_value_under_deadline(self):
        self.assertEqual(with_timeout(lambda: 42, seconds=1.0), 42)

    def test_raises_on_deadline_miss(self):
        with self.assertRaises(TimeoutError_):
            with_timeout(lambda: time.sleep(2), seconds=0.2, label="sleep")

    def test_propagates_inner_exception(self):
        def _bad():
            raise ValueError("inner")
        with self.assertRaises(ValueError):
            with_timeout(_bad, seconds=1.0)


class TestWithRetry(unittest.TestCase):

    def test_returns_first_success(self):
        self.assertEqual(with_retry(lambda: 7, max_attempts=3), 7)

    def test_retries_then_succeeds(self):
        attempts = {"n": 0}

        def _flaky():
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise OSError("transient")
            return "ok"

        t0 = time.time()
        out = with_retry(_flaky, max_attempts=5, base_delay=0.05)
        dt = time.time() - t0
        self.assertEqual(out, "ok")
        self.assertEqual(attempts["n"], 3)
        # 2 retries × ~0.05 + 0.10 ≈ 0.15 s; assert upper bound.
        self.assertLess(dt, 1.0)

    def test_gives_up_after_max_attempts(self):
        attempts = {"n": 0}

        def _always_fails():
            attempts["n"] += 1
            raise OSError(f"boom #{attempts['n']}")

        with self.assertRaises(OSError):
            with_retry(_always_fails, max_attempts=3, base_delay=0.01)
        self.assertEqual(attempts["n"], 3)

    def test_does_not_retry_value_errors(self):
        attempts = {"n": 0}

        def _bad():
            attempts["n"] += 1
            raise ValueError("structured")

        with self.assertRaises(ValueError):
            with_retry(_bad, max_attempts=3, retry_on=(OSError,))
        self.assertEqual(attempts["n"], 1)


class TestValidateColumns(unittest.TestCase):

    def test_passes_when_all_present(self):
        validate_columns("x", ("a", "b", "c"), ["a", "c"])  # no exception

    def test_raises_with_missing_listed(self):
        with self.assertRaises(SchemaError) as ctx:
            validate_columns("x", ("a", "b"), ["a", "c", "d"])
        msg = str(ctx.exception)
        self.assertIn("'c'", msg)
        self.assertIn("'d'", msg)

    def test_empty_request_is_noop(self):
        validate_columns("x", ("a", "b"), [])


if __name__ == "__main__":
    unittest.main()