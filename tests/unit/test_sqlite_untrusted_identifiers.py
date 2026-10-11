"""Regression test: untrusted table names must never reach SQL.

v0.6.1 security fix. Table names are discovered from ``sqlite_master``
— that is, they come from the third-party .sqlite file the operator
pointed SILOS at. They are untrusted input.

Interpolating them into ``PRAGMA table_info("{table}")`` was a real
injection: a table whose name contains a double quote produced
``OperationalError: unrecognized token: "")"`` and aborted
``assets()`` for the entire silo.
"""

from __future__ import annotations

import logging
import sqlite3
import unittest

from silos_mesh.connectors import open_silo
from silos_mesh.connectors.sqlite_connector import SQLiteConnector


def _build_hostile_db(path) -> list[str]:
    """Create a db containing one table with a quote in its name."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE good (id TEXT)")
    conn.execute("INSERT INTO good VALUES ('a')")
    # SQLite refuses to CREATE such a name directly, but ALTER TABLE
    # ... RENAME TO accepts a quoted name with the quote doubled, so
    # the stored name really does contain a bare double quote.
    conn.execute('ALTER TABLE good RENAME TO "inj"" "')
    conn.execute("CREATE TABLE other (id TEXT)")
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
        self.assertTrue(
            any('"' in n for n in self.names),
            f"regression fixture failed to create a quoted table: {self.names}",
        )

    def test_assets_does_not_raise_on_a_hostile_table(self):
        """Before the fix this raised OperationalError and lost the silo."""
        c = open_silo(f"sqlite:{self.db}", "hostile")
        try:
            assets = c.assets()
        finally:
            c.close()
        self.assertIsInstance(assets, list)

    def test_safe_tables_still_register(self):
        """One bad table must not cost the operator the whole silo."""
        c = open_silo(f"sqlite:{self.db}", "hostile")
        try:
            names = {a.name for a in c.assets()}
        finally:
            c.close()
        self.assertIn("other", names)
        self.assertNotIn('inj" ', names)

    def test_the_skip_is_logged_not_silent(self):
        """Skipping data silently would hide a connected silo."""
        c = open_silo(f"sqlite:{self.db}", "hostile")
        try:
            with self.assertLogs("silos_mesh.connectors.sqlite_connector",
                                 level=logging.WARNING) as cap:
                c.assets()
        finally:
            c.close()
        joined = "\n".join(cap.output)
        self.assertIn("skipping table", joined)
        self.assertIn('inj', joined)

    def test_validate_identifier_rejects_quotes(self):
        for bad in ('inj" ', "a'; DROP TABLE good; --", "with space",
                    "with-dash", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    SQLiteConnector._validate_identifier("table", bad)

    def test_validate_identifier_accepts_ordinary_names(self):
        for good in ("customers", "t_clientes_2024", "_tmp", "ABC123"):
            with self.subTest(good=good):
                SQLiteConnector._validate_identifier("table", good)

    def test_probe_table_validates_before_any_sql(self):
        """The guard must sit in front of the statement, not after it."""
        import sqlite3 as s3
        c = open_silo(f"sqlite:{self.db}", "hostile")
        try:
            with self.assertRaises(ValueError):
                c._probe_table('inj" ')
        finally:
            c.close()
        # And the database is untouched.
        conn = sqlite3.connect(self.db)
        try:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]
        finally:
            conn.close()
        self.assertIn('inj" ', tables)
        self.assertIn("other", tables)
        self.assertIsNotNone(s3)


if __name__ == "__main__":
    unittest.main()