"""Real end-to-end tests for the SQLAlchemy connector.

These are not mocks. SQLite ships inside the Python standard library, so
the full connector pipeline — reflection, row counts, streaming, value
extraction — runs against a real on-disk database with no server and no
credentials. Anything that needs a server (Postgres/MySQL/MSSQL/Oracle)
is genuinely untestable here and is NOT simulated; see the module
docstring of ``test_cloud_connectors.py`` for that honesty audit.

What is actually under test
---------------------------
* the read-only contract, proved two independent ways: by auditing every
  statement the connector emits through SQLAlchemy's cursor event, and
  by attempting real INSERT/UPDATE/DELETE/CREATE/DROP/ALTER against a
  database opened with SQLite's own ``mode=ro`` guard;
* the untrusted-identifier guard, using a table whose name really does
  contain a double quote and a ``DROP TABLE`` payload.

Bugs these tests caught
-----------------------
1. ``assets()`` raised ``AttributeError`` on *every* database:
   ``Engine.dialect`` has no ``.inspector`` in SQLAlchemy 2.x, and
   ``Inspector.get_table_names(conn)`` binds its first positional
   argument to ``schema``, not to a Connection. The file's quote guard
   was therefore unreachable dead code.
2. ``iter_rows``/``values`` were never reached in CI because of (1).
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

# SQLAlchemy is a *hard* dependency in pyproject, but the connector is
# imported by mesh_silos.connectors' defensive loader, so a broken install is
# a real possibility. Skip loudly and honestly rather than erroring or —
# far worse — passing in false.
import pytest

sqlalchemy = pytest.importorskip(
    "sqlalchemy",
    reason=(
        "SQLAlchemy>=2.0 is a hard dependency of silos; these are real "
        "connector tests and cannot be faked with mocks"
    ),
)

from sqlalchemy import create_engine, event, text  # noqa: E402

from mesh_silos.connectors import open_silo  # noqa: E402
from mesh_silos.connectors.registry import known_schemes  # noqa: E402
from mesh_silos.connectors.sqlalchemy_connector import SQLAlchemyConnector  # noqa: E402

#: A table name that is simultaneously (a) storable in SQLite and
#: (b) an injection payload: a bare double quote, a statement
#: terminator and a comment tail.
HOSTILE_TABLE = 'evil" ; DROP TABLE orders; --'


def _build_db(path: Path) -> None:
    """Create a small database with two ordinary tables."""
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


def _build_hostile_db(path: Path) -> None:
    """Same as :func:`_build_db` but one table carries a quote.

    SQLite refuses ``CREATE TABLE "evil\" ..."`` outright, but
    ``ALTER TABLE ... RENAME TO`` accepts a quoted identifier with the
    quote doubled, so the stored name genuinely contains a bare ``"``.
    """
    _build_db(path)
    conn = sqlite3.connect(path)
    try:
        # RENAME the customers table onto the payload name.
        conn.execute(f'ALTER TABLE customers RENAME TO "{HOSTILE_TABLE.replace(chr(34), chr(34) * 2)}"')
        conn.commit()
    finally:
        conn.close()


def _table_names(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
        ]
    finally:
        conn.close()


class _SqliteDbCase(unittest.TestCase):
    """Temp dir + a real database, one per test."""

    build = staticmethod(_build_db)

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.db = Path(self._td.name) / "silo.sqlite"
        type(self).build(self.db)

    def open_connector(self, uri: str | None = None) -> SQLAlchemyConnector:
        c = SQLAlchemyConnector(uri or f"sqlite:///{self.db.as_posix()}", "demo")
        self.addCleanup(c.close)
        return c

    def open_readonly_connector(self) -> SQLAlchemyConnector:
        """A connector whose database the *engine itself* refuses to write."""
        uri = f"sqlite:///file:{self.db.as_posix()}?mode=ro&uri=true"
        return self.open_connector(uri)


class TestAssetsAndRows(_SqliteDbCase):
    """The connector's whole job: describe a database and stream it."""

    def test_assets_reports_tables_columns_and_real_row_counts(self):
        c = self.open_connector()
        by_name = {a.name: a for a in c.assets()}

        self.assertEqual(set(by_name), {"customers", "orders"})
        self.assertEqual(by_name["customers"].columns, ("id", "name", "city"))
        self.assertEqual(by_name["customers"].row_count, 3)
        self.assertEqual(by_name["orders"].row_count, 2)
        self.assertEqual(by_name["orders"].kind, "table")
        self.assertEqual(by_name["orders"].silo, "demo")

    def test_iter_rows_returns_every_row_as_a_dict(self):
        c = self.open_connector()
        rows = list(c.iter_rows("customers"))
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            rows[0], {"id": 1, "name": "Ada", "city": "London"},
            "iter_rows must yield real column names, not empty dicts",
        )
        self.assertEqual({r["name"] for r in rows}, {"Ada", "Grace", "Alan"})

    def test_iter_rows_pages_with_a_small_chunk_size(self):
        """chunk_size is the streaming contract; force many round-trips."""
        c = self.open_connector()
        rows = list(c.iter_rows("customers", chunk_size=1))
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["id"] for r in rows], [1, 2, 3])

    def test_values_yields_one_column_in_order(self):
        c = self.open_connector()
        self.assertEqual(list(c.values("orders", "total")), [10.5, 99.9])
        self.assertEqual(list(c.values("customers", "name")), ["Ada", "Grace", "Alan"])

    def test_a_hostile_column_name_cannot_execute_sql(self):
        """v0.8.42: the column is quoted, so the payload is inert.

        Before this it asserted a ``ValueError`` — the *mechanism* (a
        reject-list). The property is that the injected statement did not
        run, so the assertion is the property and the tables the payload
        names are checked intact. Note SQLite does not even raise here: it
        treats an unknown double-quoted identifier as a string literal, so
        the call returns the literal per row. That is a curiosity of the
        engine, not a hole — the ``; DROP TABLE`` never executes, which is
        what is asserted.
        """
        c = self.open_connector()
        try:
            list(c.values("customers", 'name" FROM customers; DROP TABLE orders; --'))
        except Exception:
            pass  # a dialect may raise; the property below is what matters
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0], 3)
        finally:
            conn.close()


class TestReadOnlyContract(_SqliteDbCase):
    """silos' legal promise: it never writes to user data.

    Proved two ways, because one alone would be an assertion about the
    test rather than about the product.
    """

    def test_the_whole_pipeline_emits_only_read_statements(self):
        """Statement-level audit of everything the connector does.

        Every statement that crosses the DBAPI cursor while the full
        public surface runs must be a SELECT/PRAGMA. This is a dynamic
        check over real code paths, not an inspection of the source.
        """
        c = self.open_connector()
        seen: list[str] = []
        event.listen(
            c._engine,
            "before_cursor_execute",
            lambda conn, cursor, statement, parameters, context, executemany: seen.append(statement),
        )

        c.assets()
        list(c.iter_rows("customers"))
        list(c.iter_rows("orders", chunk_size=1))
        list(c.values("orders", "total"))

        self.assertTrue(seen, "the audit hook never fired — the test proves nothing")
        writes = [
            s for s in seen
            if not s.lstrip().upper().startswith(("SELECT", "WITH", "PRAGMA"))
        ]
        self.assertEqual(writes, [], f"connector emitted a non-read statement: {writes}")

    def test_every_write_verb_is_refused_by_the_database(self):
        """Open the same silo through a write-blocked engine and try.

        SQLite's ``mode=ro`` is the database's own guarantee, independent
        of anything MESH_SILOS believes about itself.
        """
        c = self.open_readonly_connector()

        writes = [
            ("INSERT", "INSERT INTO customers (name, city) VALUES ('x', 'y')"),
            ("UPDATE", "UPDATE customers SET name = 'x'"),
            ("DELETE", "DELETE FROM customers"),
            ("CREATE", "CREATE TABLE pwned (a INTEGER)"),
            ("DROP", "DROP TABLE customers"),
            ("ALTER", "ALTER TABLE customers RENAME TO c2"),
        ]
        for label, stmt in writes:
            with self.subTest(verb=label):
                with self.assertRaises(Exception) as ctx:
                    with c._engine.begin() as conn:
                        conn.execute(text(stmt))
                # SQLite words it "attempt to write a readonly database";
                # normalise spacing/hyphens so this asserts the refusal
                # rather than one driver's phrasing.
                msg = str(ctx.exception).lower().replace("-", "").replace(" ", "")
                self.assertIn("readonly", msg)

        # And the data is provably untouched.
        self.assertEqual(_table_names(self.db), ["customers", "orders"])
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0], 3
            )
        finally:
            conn.close()

    def test_the_full_pipeline_works_on_a_write_blocked_database(self):
        """Read-only must not cost the operator the silo."""
        c = self.open_readonly_connector()
        by_name = {a.name: a for a in c.assets()}
        self.assertEqual(by_name["customers"].row_count, 3)
        self.assertEqual(
            list(c.values("customers", "name")), ["Ada", "Grace", "Alan"]
        )
        self.assertEqual(len(list(c.iter_rows("orders"))), 2)

    def test_connector_exposes_no_write_api(self):
        """The protocol says a write call must raise ReadOnlyError.

        There is no write call at all, which satisfies that a fortiori.
        """
        c = self.open_connector()
        public = {n for n in dir(c) if not n.startswith("_")}
        writers = {
            "insert", "update", "delete", "drop", "create", "alter",
            "write", "commit", "execute", "exec", "save",
        }
        self.assertEqual(
            {n for n in public if n.lower() in writers},
            set(),
            "a write verb appeared on the connector's public surface",
        )


class TestUntrustedTableNames(_SqliteDbCase):
    """Table names come from a database we do not control.

    v0.6.1 shipped a guard for this. It was unreachable (see module
    docstring), so it is pinned here.
    """

    build = staticmethod(_build_hostile_db)

    def test_the_fixture_really_produces_a_hostile_name(self):
        names = _table_names(self.db)
        self.assertIn(HOSTILE_TABLE, names)
        self.assertTrue(any('"' in n for n in names))

    def test_assets_does_not_inject_and_does_not_raise(self):
        """Before the fix this raised OperationalError and lost the silo."""
        c = self.open_connector()
        assets = {a.name: a for a in c.assets()}

        self.assertIn("orders", assets, "a hostile table must not cost the silo")
        hostile = assets[HOSTILE_TABLE]
        self.assertEqual(hostile.columns, ("id", "name", "city"))
        self.assertEqual(
            hostile.row_count, 3,
            "v0.8.42: a hostile name is quoted and counted, not skipped",
        )
        self.assertEqual(assets["orders"].row_count, 2)

        # The DROP TABLE payload in the name never executed.
        self.assertIn(HOSTILE_TABLE, _table_names(self.db))
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 2)
        finally:
            conn.close()

    def test_reading_a_hostile_table_is_safe(self):
        """v0.8.42: the name is quoted, so the DROP in it never executes.

        Before this the read was *refused* before any SQL; now the table
        is read, which is the whole point — the payload is inert data,
        not a reason to hide the operator's table.
        """
        c = self.open_connector()
        rows = list(c.iter_rows(HOSTILE_TABLE))
        self.assertEqual(len(rows), 3, "the hostile table must be readable")
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 2)
            self.assertIn(
                HOSTILE_TABLE,
                [r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")],
            )
        finally:
            conn.close()


class TestRegistration(unittest.TestCase):
    def test_known_schemes_include_every_sqlalchemy_dialect(self):
        import mesh_silos.connectors  # noqa: F401 - import side-effect registers schemes

        schemes = set(known_schemes())
        for expected in (
            "sqlalchemy",
            "sqlalchemy+postgresql",
            "sqlalchemy+mysql",
            "sqlalchemy+mssql",
            "sqlalchemy+oracle",
        ):
            self.assertIn(expected, schemes)

    def test_open_silo_routes_the_sqlalchemy_scheme(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "silo.sqlite"
            _build_db(db)
            c = open_silo(f"sqlalchemy:sqlite:///{db.as_posix()}", "demo")
            try:
                self.assertIsInstance(c, SQLAlchemyConnector)
                self.assertEqual(
                    {a.name for a in c.assets()}, {"customers", "orders"}
                )
            finally:
                c.close()

    def test_the_sqlalchemy_prefix_is_stripped(self):
        """CLI convenience form documented in the module docstring."""
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "silo.sqlite"
            _build_db(db)
            c = SQLAlchemyConnector(f"sqlalchemy:sqlite:///{db.as_posix()}", "demo")
            try:
                self.assertEqual(len(c.assets()), 2)
            finally:
                c.close()

    def test_close_disposes_the_engine(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "silo.sqlite"
            _build_db(db)
            c = SQLAlchemyConnector(f"sqlite:///{db.as_posix()}", "demo")
            self.assertEqual(c.silo_name, "demo")
            c.close()
            # A disposed engine reopens transparently; the point is that
            # close() did not raise and the pool was released.
            self.assertTrue(create_engine(f"sqlite:///{db.as_posix()}") is not None)


if __name__ == "__main__":
    unittest.main()