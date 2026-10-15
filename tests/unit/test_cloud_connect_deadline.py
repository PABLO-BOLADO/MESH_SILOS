"""The warehouse connect must fail, not hang. Both directions.

The defect: pointing MESH_SILOS at an unreachable warehouse left the process
running indefinitely. Measured in the Docker image, over ten minutes with
no error and no timeout -- the worst possible failure for an operator in
an air-gapped network, because nothing comes back.

`connect_timeout` / `socket_timeout` were tried and did not fix it: the
driver reads them and does not let them bound the *initial* connect, and
hostname resolution alone blocks. So the wait is bounded in
`CloudConnectorBase.__init__` instead.

These tests use a `sleep` for a warehouse rather than a blackholed
address, so they are deterministic and need no network. The blackholed
address is the thing that made this unprovable for hours; a sleep is the
same shape without the wait.

Run:  python -m pytest tests/unit/test_cloud_connect_deadline.py -q
"""

from __future__ import annotations

import time
import unittest
import urllib.parse

from mesh_silos.connectors.cloud import (
    DEFAULT_CONNECT_DEADLINE,
    CloudConnectorBase,
    WarehouseUnreachable,
    _connect_deadline,
    _open_within_deadline,
)


def parsed(dsn: str) -> urllib.parse.ParseResult:
    return urllib.parse.urlparse(dsn)


class TestDeadlineParsing(unittest.TestCase):
    def test_a_bare_dsn_still_has_a_finite_deadline(self):
        """The regression: no deadline at all is what produced the hang."""
        for dsn in ("snowflake://u@a/db", "databricks://t@h/sql/1.0/w/x"):
            with self.subTest(dsn=dsn):
                self.assertEqual(_connect_deadline(parsed(dsn)), DEFAULT_CONNECT_DEADLINE)
                self.assertGreater(_connect_deadline(parsed(dsn)), 0)

    def test_the_dsn_can_override_it(self):
        self.assertEqual(
            _connect_deadline(parsed("snowflake://u@a/db?connect_deadline=7")), 7)

    def test_a_nonsense_deadline_falls_back_rather_than_being_honoured(self):
        """Zero would make every warehouse unreachable, including the
        working one; a bad value must not silently become that."""
        for value in ("abc", "0", "-5", ""):
            with self.subTest(value=value):
                self.assertEqual(
                    _connect_deadline(parsed(f"snowflake://u@a/db?connect_deadline={value}")),
                    DEFAULT_CONNECT_DEADLINE,
                )


class TestTheWaitIsBounded(unittest.TestCase):
    """The property the whole change exists for."""

    def test_a_hanging_open_raises_instead_of_hanging(self):
        calls: list[float] = []

        def never_answers() -> None:
            calls.append(time.perf_counter())
            time.sleep(60)
            raise AssertionError("should have been abandoned")

        t0 = time.perf_counter()
        with self.assertRaises(WarehouseUnreachable) as caught:
            _open_within_deadline(never_answers, 1, "snowflake://u@a/db", "dw")
        elapsed = time.perf_counter() - t0

        self.assertLess(elapsed, 10, f"waited {elapsed:.1f}s, so it still hangs")
        self.assertIn("dw", str(caught.exception))
        self.assertIn("did not answer", str(caught.exception))

    def test_an_open_that_answers_in_time_is_returned_untouched(self):
        """The other direction. A deadline that fires on a working
        warehouse would be a fix that breaks the product."""
        sentinel = object()
        result = _open_within_deadline(lambda: sentinel, 30, "snowflake://u@a/db", "ok")
        self.assertIs(result, sentinel)

    def test_a_driver_error_is_not_rewritten_into_an_unreachable_one(self):
        """The deadline must not swallow the driver's own diagnosis."""
        class DriverSays(OSError):
            pass

        def auth_failed() -> None:
            raise DriverSays("JWT token is invalid")

        with self.assertRaises(DriverSays) as caught:
            _open_within_deadline(auth_failed, 30, "snowflake://u@a/db", "s")
        self.assertNotIsInstance(caught.exception, WarehouseUnreachable)
        self.assertIn("JWT", str(caught.exception))


class TestTheConnectorUsesIt(unittest.TestCase):
    def test_the_base_class_bounds_its_own_open(self):
        """Not a helper that is tested and then not wired up -- which is
        the shape of two of the defects this project has already found."""
        class Hanging(CloudConnectorBase):
            def _open(self) -> None:
                time.sleep(60)

            def _list_tables(self) -> list[str]:
                return []

            def _columns_of(self, table: str) -> list[str]:
                return []

        t0 = time.perf_counter()
        with self.assertRaises(WarehouseUnreachable):
            Hanging("snowflake://u@a/db?connect_deadline=1", "dw")
        self.assertLess(time.perf_counter() - t0, 10)

    def test_warehouse_unreachable_is_a_timeout_error(self):
        """So an existing `except TimeoutError` around a silo still
        catches it, and the exception is not a novel thing a caller has
        to learn."""
        self.assertTrue(issubclass(WarehouseUnreachable, TimeoutError))


if __name__ == "__main__":
    unittest.main()