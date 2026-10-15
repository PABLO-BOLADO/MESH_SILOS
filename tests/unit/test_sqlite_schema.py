"""SQLite connector schema validation tests."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from mesh_silos.connectors.sqlite_connector import SQLiteConnector
from mesh_silos.connectors.resilience import SchemaError


def _make_db() -> Path:
    with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as f:
        path = Path(f.name)
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, email TEXT)")
    conn.executemany("INSERT INTO customers VALUES (?, ?, ?)",
                     [(1, "Ana", "ana@example.com"), (2, "Bruno", "bruno@example.com")])
    conn.commit()
    conn.close()
    return path


class TestSQLiteSchema(unittest.TestCase):

    def setUp(self) -> None:
        self.path = _make_db()
        self.connector = SQLiteConnector(f"sqlite:{self.path}", "test")

    def tearDown(self) -> None:
        self.connector.close()
        self.path.unlink(missing_ok=True)

    def test_values_raises_schema_error_for_missing_column(self):
        with self.assertRaises(SchemaError) as ctx:
            list(self.connector.values("customers", "does_not_exist"))
        self.assertIn("does_not_exist", str(ctx.exception))

    def test_values_returns_values_for_existing_column(self):
        out = list(self.connector.values("customers", "email"))
        self.assertEqual(out, ["ana@example.com", "bruno@example.com"])

    def test_iter_rows_returns_dicts(self):
        out = list(self.connector.iter_rows("customers"))
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["name"], "Ana")

    def test_assets_lists_columns(self):
        assets = self.connector.assets()
        self.assertEqual(len(assets), 1)
        self.assertIn("email", assets[0].columns)


if __name__ == "__main__":
    unittest.main()