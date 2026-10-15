"""A SQLite URL behind this connector is read-only. Whatever it asks for.

The finding
-----------
``_force_readonly_sqlite`` used to **return early when the DSN already
carried a ``mode``**, on the reasoning that an explicit mode is the
operator's choice. Measured through the public API with
``sqlalchemy:sqlite:///<db>?mode=rwc``: the engine came back genuinely
read-write and a write landed in the file. ``POST /api/silos`` answered
201. The statement guard refused the write afterwards, so nothing was
exploitable — but the DPIA's "enforced by the driver, not a guard
function" was a *default*, one classifier-width away from a write into
a customer's database.

How this file asserts it
------------------------
**On the layer, never on the fact that "something raised".** A write
attempted through the engine proves nothing about read-only: the hook
would refuse it on a handle SQLite considers writable, and that is
exactly the defect. Every write here is issued on the raw DBAPI
connection (``conn.connection.driver_connection``), which bypasses
``before_cursor_execute`` entirely. What refuses it there can only be
SQLite, and each test also pins the exception *type* so a hook refusal
cannot be mistaken for a driver one, plus the silo's sha256 and its
neighbourhood, so a write that "succeeded but did not commit" cannot
hide either.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

import pytest

sqlalchemy = pytest.importorskip(
    "sqlalchemy",
    reason=(
        "SQLAlchemy>=2.0 is a hard dependency of silos; a claim about "
        "what the driver does cannot be asserted with a mock"
    ),
)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.exc import OperationalError as SAOperationalError  # noqa: E402

from mesh_silos.connectors.sqlalchemy_connector import (  # noqa: E402
    SQLAlchemyConnector,
    _force_readonly_sqlite,
)
from mesh_silos.connectors.sqlite_connector import ReadOnlyViolationError  # noqa: E402

#: SQLite's own sidecars. Their appearance next to a customer silo is
#: itself a mutation, even when the main file round-trips unchanged.
SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")

#: Every spelling an operator (or an attacker with a DSN) might use,
#: including the one from the finding, a duplicate key, a case
#: variation and a value SQLite itself would reject.
MODE_SPELLINGS = (
    "?mode=rwc",           # the finding: read-write-create
    "?mode=rw&uri=true",   # explicitly URI-aware and still writable
    "?mode=ro&uri=true",   # already correct — must stay correct
    "?mode=RWC&uri=true",  # upper case
    "?mode=Rwc&uri=true",  # mixed case
    "?mode=ro&mode=rwc&uri=true",  # duplicate key
    "?mode=bogus&uri=true",  # SQLite would raise "no such access mode"
    "?mode=rwc&uri=false",  # switch the control itself off
    "?timeout=30&mode=rwc",  # unrelated params must survive
)


def _build_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, city TEXT)"
        )
        conn.executemany(
            "INSERT INTO customers (name, city) VALUES (?, ?)",
            [("Ada", "London"), ("Grace", "NYC"), ("Alan", "Cambridge")],
        )
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, total REAL)")
        conn.executemany("INSERT INTO orders (total) VALUES (?)", [(10.5,), (99.9,)])
        conn.commit()
    finally:
        conn.close()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sidecars(db: Path) -> list[str]:
    return [
        f"{db.name}{suffix}"
        for suffix in SIDECAR_SUFFIXES
        if Path(f"{db}{suffix}").exists()
    ]


def _row_count(db: Path) -> int:
    """Count through an independent handle, so nothing is self-reported."""
    conn = sqlite3.connect(db)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0])
    finally:
        conn.close()


class _SqliteUrlCase(unittest.TestCase):
    """A fresh temp dir and a real database per test. Never shared."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.dir = Path(self._td.name)
        self.db = self.dir / "silo.sqlite"
        _build_db(self.db)
        self.addCleanup(self._assert_untouched, "setUp")

    def _assert_untouched(self, stage: str) -> None:
        """Registered as a cleanup so a test that aborts half-way cannot
        hide that it already wrote."""
        leftovers = _sidecars(self.db)
        self.assertEqual(
            leftovers, [],
            f"a WAL/rollback sidecar was left next to the customer silo "
            f"after {stage}: {leftovers}",
        )

    def open_connector(self, query: str = "", *, via_api: bool = True) -> SQLAlchemyConnector:
        """Open through the same string the API/CLI accepts."""
        path = self.db.as_posix()
        uri = (
            f"sqlalchemy:sqlite:///{path}{query}"
            if via_api
            else f"sqlite:///{path}{query}"
        )
        c = SQLAlchemyConnector(uri, "demo")
        self.addCleanup(c.close)
        return c

    def driver_write(self, connector: SQLAlchemyConnector, statement: str):
        """Attempt a write on the raw DBAPI handle.

        ``before_cursor_execute`` does not fire on this path, so the
        exception returned here came from SQLite and from nothing else.
        Returns the exception, or ``None`` if the write went through.
        """
        with connector._engine.connect() as conn:
            raw = conn.connection.driver_connection
            try:
                raw.execute(statement)
            except Exception as exc:  # noqa: BLE001 - the evidence
                return exc
        return None

    def assert_driver_refused(self, connector: SQLAlchemyConnector, query: str) -> str:
        """The whole point of the fix, asserted in one place."""
        before = self._sha_before()
        rows_before = _row_count(self.db)
        exc = self.driver_write(
            connector, "INSERT INTO customers (name, city) VALUES ('evil', 'nowhere')"
        )

        self.assertIsNotNone(
            exc, f"{query or '(no query)'!r}: the raw driver handle accepted a "
            f"write, so this connector is not read-only",
        )
        self.assertNotIsInstance(
            exc, ReadOnlyViolationError,
            "the statement guard refused it — that proves nothing about the "
            "driver, and is the exact defect this file exists for",
        )
        self.assertIsInstance(
            exc, sqlite3.OperationalError,
            f"expected SQLite's own refusal, got {type(exc).__name__}: {exc}",
        )
        message = str(exc).lower().replace("-", "").replace(" ", "")
        self.assertIn(
            "readonly", message,
            f"SQLite refused, but not for read-only: {exc}",
        )

        # And the customer silo is provably unmoved.
        self.assertEqual(_row_count(self.db), rows_before, "a row was written")
        self.assertEqual(_sidecars(self.db), [], "a sidecar appeared")
        self.assertEqual(_sha256(self.db), before, "the silo file changed on disk")
        return message

    def _sha_before(self) -> str:
        return _sha256(self.db)

    def assert_engine_url_is_read_only(self, connector: SQLAlchemyConnector) -> None:
        query = make_url(str(connector._engine.url)).query
        self.assertEqual(query.get("mode"), "ro", f"engine URL: {connector._engine.url}")
        self.assertEqual(
            query.get("uri"), "true",
            "uri=true is what makes SQLite honour mode at all",
        )


class TestTheFindingIsClosed(_SqliteUrlCase):
    """``?mode=rwc`` — the DSN that used to decide for itself."""

    def test_mode_rwc_yields_a_handle_sqlite_itself_refuses_to_write(self):
        c = self.open_connector("?mode=rwc")
        self.assert_engine_url_is_read_only(c)
        self.assert_driver_refused(c, "?mode=rwc")

    def test_the_refusal_is_not_the_statement_guard(self):
        """Both layers, told apart, on the same handle.

        Through the engine the guard refuses — that is the *second*
        layer and it was never the interesting one. On the raw handle,
        where the guard does not exist, SQLite must refuse as well. If
        only the first of these ever fires, the finding is back.
        """
        c = self.open_connector("?mode=rwc")
        with self.assertRaises(ReadOnlyViolationError) as guard:
            with c._engine.begin() as conn:
                conn.execute(text("INSERT INTO customers (name) VALUES ('evil')"))
        self.assertIn("INSERT", str(guard.exception))

        exc = self.driver_write(c, "INSERT INTO customers (name) VALUES ('evil')")
        self.assertIsInstance(exc, sqlite3.OperationalError)
        self.assertNotIsInstance(exc, ReadOnlyViolationError)

    def test_the_silo_is_byte_identical_after_the_attempts(self):
        before = self._sha_before()
        c = self.open_connector("?mode=rwc")
        self.driver_write(c, "INSERT INTO customers (name) VALUES ('evil')")
        with self.assertRaises(ReadOnlyViolationError):
            with c._engine.begin() as conn:
                conn.execute(text("UPDATE customers SET name='evil'"))
        self.assertEqual(_sha256(self.db), before)
        self.assertEqual(_row_count(self.db), 3)


class TestEveryModeSpellingIsCovered(_SqliteUrlCase):
    """One rule: whatever the DSN says, the handle is read-only."""

    def test_each_spelling_is_overridden_and_refused_by_sqlite(self):
        for query in MODE_SPELLINGS:
            with self.subTest(query=query):
                c = self.open_connector(query)
                self.assert_engine_url_is_read_only(c)
                self.assert_driver_refused(c, query)

    def test_unrelated_query_parameters_survive_the_rewrite(self):
        c = self.open_connector("?timeout=30&mode=rwc")
        query = make_url(str(c._engine.url)).query
        self.assertEqual(query.get("timeout"), "30")
        self.assertEqual(query.get("mode"), "ro")

    def test_every_write_verb_is_refused_by_the_driver(self):
        c = self.open_connector("?mode=rwc")
        writes = (
            "INSERT INTO customers (name, city) VALUES ('x', 'y')",
            "UPDATE customers SET name = 'x'",
            "DELETE FROM customers",
            "CREATE TABLE pwned (a INTEGER)",
            "DROP TABLE customers",
            "ALTER TABLE customers RENAME TO c2",
        )
        before = self._sha_before()
        for stmt in writes:
            with self.subTest(stmt=stmt):
                exc = self.driver_write(c, stmt)
                self.assertIsInstance(
                    exc, sqlite3.OperationalError,
                    f"{stmt!r} was not refused by SQLite: {exc!r}",
                )
                self.assertIn(
                    "readonly", str(exc).lower().replace("-", ""),
                )
        self.assertEqual(_sha256(self.db), before)

    def test_the_override_is_logged_rather_than_silent(self):
        """An operator whose DSN was overridden has to be told."""
        with self.assertLogs(
            "mesh_silos.connectors.sqlalchemy_connector", level=logging.WARNING
        ) as cap:
            self.open_connector("?mode=rwc")
        joined = "\n".join(cap.output)
        self.assertIn("mode", joined)
        self.assertIn("rwc", joined)
        self.assertIn("read-only", joined)

    def test_an_already_correct_url_is_not_announced_as_overridden(self):
        with self.assertNoLogs(
            "mesh_silos.connectors.sqlalchemy_connector", level=logging.WARNING
        ):
            c = self.open_connector("?mode=ro&uri=true")
        self.assert_engine_url_is_read_only(c)
        self.assert_driver_refused(c, "?mode=ro&uri=true")


class TestOtherDialectsAreUntouched(_SqliteUrlCase):
    """``mode=ro`` is a SQLite concept; adding it elsewhere is vandalism."""

    def test_a_non_sqlite_url_is_returned_byte_identical(self):
        cases = (
            "postgresql://user:pw@host:5432/db",
            "postgresql+psycopg://user:pw@host:5432/db?sslmode=require",
            "mysql+pymysql://user:pw@host/db?charset=utf8mb4",
            "mssql+pyodbc://user:pw@host/db?driver=ODBC+Driver+18+for+SQL+Server",
            "oracle+oracledb://user:pw@host/db?service_name=orcl",
            "not a url at all",
        )
        for uri in cases:
            with self.subTest(uri=uri):
                self.assertEqual(
                    _force_readonly_sqlite(uri), uri,
                    "a non-SQLite DSN must come out exactly as it went in",
                )

    def test_a_postgresql_url_is_not_corrupted_by_the_rewrite(self):
        """Checked on the URL, because the driver is not installed here.

        ``create_engine`` for PostgreSQL needs psycopg, which is an
        optional dependency this air-gapped environment does not have,
        so the assertion is on what the rewrite produces rather than on
        a connection this test must not pretend to make.
        """
        uri = "postgresql+psycopg://user:pw@host:5432/db?sslmode=require"
        out = _force_readonly_sqlite(uri)
        parsed = make_url(out)
        self.assertEqual(parsed.get_backend_name(), "postgresql")
        self.assertEqual(parsed.database, "db")
        self.assertEqual(parsed.query.get("sslmode"), "require")
        self.assertNotIn("mode", parsed.query)
        self.assertNotIn("uri", parsed.query)
        self.assertNotIn("file:", out)
        self.assertEqual(parsed.username, "user")

    def test_the_sqlitepysqlite_dialect_is_still_forced(self):
        """A different SQLite driver is still SQLite."""
        out = _force_readonly_sqlite(f"sqlite+pysqlite:///{self.db.as_posix()}?mode=rwc")
        self.assertEqual(make_url(out).query.get("mode"), "ro")


class TestInMemorySqlite(_SqliteUrlCase):
    """``:memory:`` was exempt because it has no file to protect.

    Measured: it is just as writable, and a database MESH_SILOS may not
    write can never hold anything worth writing, so the exemption was
    a hole with a rationalisation attached. It is read-only now too,
    as ``file::memory:?mode=ro``.
    """

    def test_in_memory_is_read_only_and_still_reads(self):
        for uri in ("sqlite://", "sqlite:///:memory:", "sqlite:///file::memory:"):
            with self.subTest(uri=uri):
                c = SQLAlchemyConnector(uri, "demo")
                self.addCleanup(c.close)
                self.assert_engine_url_is_read_only(c)
                exc = self.driver_write(c, "CREATE TABLE pwned (a INTEGER)")
                self.assertIsInstance(
                    exc, sqlite3.OperationalError,
                    f"{uri!r} still accepted a write: {exc!r}",
                )
                self.assertIn("readonly", str(exc).lower().replace("-", ""))
                # Read-only must not cost the operator the silo.
                self.assertEqual(c.assets(), [])
                with c._engine.connect() as conn:
                    self.assertEqual(conn.execute(text("SELECT 1")).scalar(), 1)

    def test_an_in_memory_url_cannot_smuggle_rwc_through(self):
        c = SQLAlchemyConnector("sqlite:///:memory:?mode=rwc", "demo")
        self.addCleanup(c.close)
        self.assert_engine_url_is_read_only(c)
        self.assertIsInstance(
            self.driver_write(c, "CREATE TABLE pwned (a INTEGER)"),
            sqlite3.OperationalError,
        )


class TestReadsStillWork(_SqliteUrlCase):
    """A control that breaks reading is not a control."""

    def test_the_full_read_pipeline_survives_every_spelling(self):
        for query in ("", "?mode=rwc", "?mode=rw&uri=true", "?mode=RWC&uri=true"):
            with self.subTest(query=query):
                c = self.open_connector(query)
                before = self._sha_before()
                by_name = {a.name: a for a in c.assets()}
                self.assertEqual(set(by_name), {"customers", "orders"})
                self.assertEqual(by_name["customers"].row_count, 3)
                self.assertEqual(by_name["orders"].row_count, 2)
                self.assertEqual(
                    {r["name"] for r in c.iter_rows("customers")},
                    {"Ada", "Grace", "Alan"},
                )
                self.assertEqual(sorted(c.values("orders", "total")), [10.5, 99.9])
                self.assertEqual(_sha256(self.db), before, "reading wrote to the silo")

    def test_a_database_that_does_not_exist_is_not_created(self):
        """``mode=ro`` also means MESH_SILOS cannot conjure a silo."""
        missing = self.dir / "absent.sqlite"
        c = SQLAlchemyConnector(f"sqlite:///{missing.as_posix()}", "demo")
        self.addCleanup(c.close)
        with self.assertRaises(SAOperationalError) as ctx:
            c.assets()
        self.assertIn("unable to open database file", str(ctx.exception))
        self.assertFalse(
            missing.exists(),
            "read-only must not create a database file next to a customer",
        )

    def test_a_bare_sqlite_url_is_not_rewritten_into_an_on_disk_file(self):
        """The in-memory rewrite must not invent a path."""
        before = set(self.dir.iterdir())
        c = SQLAlchemyConnector("sqlite://", "demo")
        self.addCleanup(c.close)
        self.assertIn(":memory:", make_url(str(c._engine.url)).database)
        c.assets()
        self.assertEqual(
            set(self.dir.iterdir()) - before, set(),
            "the in-memory rewrite created a file on disk",
        )


if __name__ == "__main__":
    unittest.main()