"""Untrusted table names are quoted, not rejected.

Table names are discovered from ``sqlite_master`` — they come from the
third-party .sqlite file the operator pointed MESH_SILOS at, so they are
untrusted input.

v0.6.1 met that with a reject-list: any name outside ``[A-Za-z0-9_]`` was
refused. That kept the injection out — a name carrying a ``"`` produced
``OperationalError: unrecognized token`` and aborted ``assets()`` for the
whole silo — but it also *silently skipped* any legitimate table whose
name a real schema happens to use. Measured against Northwind, whose
``Order Details`` has a space.

v0.8.40 replaces the reject-list with correct quoting, which is the SQL
standard's own answer: a hostile name becomes one inert identifier, a
name with a space is read, and nothing is skipped. These tests fail if
any of that regresses, and they assert the **property** — the injected
statement does not run and the data is readable — which holds whichever
mechanism is in place, rather than the reject-list that was one way to
get there.
"""

from __future__ import annotations

import sqlite3
import unittest

from mesh_silos.connectors import open_silo
from mesh_silos.fabric.identifiers import quote_identifier

#: The name SQLite stores after the fixture's ``ALTER TABLE ... RENAME``:
#: a bare double quote followed by a space.
HOSTILE = 'inj" '


def _build_hostile_db(path) -> list[str]:
    """Create a db with one table whose name carries a double quote."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE good (id TEXT)")
    conn.execute("INSERT INTO good VALUES ('a')")
    # SQLite refuses to CREATE such a name directly, but ALTER TABLE
    # ... RENAME TO accepts a quoted name with the quote doubled, so the
    # stored name really does contain a bare double quote.
    conn.execute('ALTER TABLE good RENAME TO "inj"" "')
    conn.execute("CREATE TABLE other (id TEXT)")
    conn.execute("INSERT INTO other VALUES ('z')")
    conn.commit()
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    conn.close()
    return names


class TestUntrustedTableNames(unittest.TestCase):

    def setUp(self) -> None:
        import tempfile
        from pathlib import Path
        self._td = tempfile.TemporaryDirectory()
        self.db = Path(self._td.name) / "hostile.sqlite"
        self.names = _build_hostile_db(self.db)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_fixture_really_produces_a_hostile_name(self):
        self.assertIn(
            HOSTILE, self.names,
            f"the regression fixture failed to create a quoted table: {self.names}",
        )

    def test_assets_does_not_raise_on_a_hostile_table(self):
        """Before v0.6.1 this raised OperationalError and lost the silo."""
        c = open_silo(f"sqlite:{self.db}", "hostile")
        try:
            assets = c.assets()
        finally:
            c.close()
        self.assertIsInstance(assets, list)

    def test_the_hostile_table_is_read_not_skipped(self):
        """v0.8.40: a name that needs quoting is no longer a reason to skip.

        The v0.6.1 reject-list dropped this table from the silo with only a
        log line — data the operator connected, gone silently. Quoting
        keeps it, so the whole table is now described *and* readable.
        """
        c = open_silo(f"sqlite:{self.db}", "hostile")
        try:
            by_name = {a.name: a for a in c.assets()}
            self.assertIn(HOSTILE, by_name)
            self.assertEqual(by_name[HOSTILE].columns, ("id",))
            self.assertEqual(by_name[HOSTILE].row_count, 1)
            self.assertEqual(list(c.values(HOSTILE, "id")), ["a"])
        finally:
            c.close()

    def test_a_space_in_a_name_is_read(self):
        """The real-world case the reject-list got wrong: ``Order Details``."""
        conn = sqlite3.connect(self.db)
        try:
            conn.execute('CREATE TABLE "Order Details" (Product TEXT)')
            conn.execute("INSERT INTO \"Order Details\" VALUES ('Chai')")
            conn.commit()
        finally:
            conn.close()
        c = open_silo(f"sqlite:{self.db}", "hostile")
        try:
            by_name = {a.name: a for a in c.assets()}
            self.assertIn("Order Details", by_name)
            self.assertEqual(by_name["Order Details"].row_count, 1)
            self.assertEqual(list(c.values("Order Details", "Product")), ["Chai"])
        finally:
            c.close()

    def test_the_injected_statement_never_executes(self):
        """The property that matters, stated independently of the mechanism."""
        c = open_silo(f"sqlite:{self.db}", "hostile")
        try:
            list(c.assets())
            list(c.values(HOSTILE, "id"))
            # Reading a name that is a payload must not run that payload.
            with self.assertRaises(Exception):
                list(c.values('x"; DROP TABLE other; --', "id"))
        finally:
            c.close()
        conn = sqlite3.connect(self.db)
        try:
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            other_rows = conn.execute("SELECT COUNT(*) FROM other").fetchone()[0]
        finally:
            conn.close()
        self.assertIn("other", tables, "an injected DROP executed")
        self.assertEqual(other_rows, 1, "the injected statement changed data")

    def test_quote_identifier_round_trips_the_hostile_name(self):
        self.assertEqual(quote_identifier(HOSTILE), '"inj"" "')

    def test_ordinary_names_still_work(self):
        c = open_silo(f"sqlite:{self.db}", "hostile")
        try:
            self.assertEqual(list(c.values("other", "id")), ["z"])
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
