"""Two ways of reading one table must agree on the row order.

``iter_rows()`` does ``SELECT *``, which is a table scan and therefore
rowid order. ``values()`` projected a single column, and SQLite answers
that from a covering index when one exists -- so on a table with a
PRIMARY KEY the same row came back in two different orders depending on
which method was called.

Measured on four rows inserted zeta, alpha, mu, beta:

    iter_rows()  -> zeta, alpha, mu, beta   (table scan)
    values()     -> alpha, beta, mu, zeta   (index order)

A caller zipping the two got silently misaligned data. Neither order is
more correct, but they have to agree.

``WITHOUT ROWID`` tables are the case where the clause must NOT be
added: they have no rowid, the table *is* the primary-key index, so a
full scan and an index scan already agree, and ``ORDER BY rowid`` would
be a syntax error.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from mesh_silos.connectors import open_silo

ROWS = [("zeta", "1"), ("alpha", "2"), ("mu", "3"), ("beta", "4")]
EXPECTED = [r[0] for r in ROWS]


class TestReadPathsAgreeOnOrder(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mesh_silos_order_")
        self.root = Path(self._tmp.name)
        self._open = []

    def tearDown(self):
        for silo in self._open:
            try:
                silo.close()
            except Exception:
                pass
        self._tmp.cleanup()

    def _sqlite(self, ddl: str, name: str = "t.sqlite") -> Path:
        path = self.root / name
        con = sqlite3.connect(path)
        con.execute(ddl)
        con.executemany("INSERT INTO t VALUES (?,?)", ROWS)
        con.commit()
        con.close()
        return path

    def _both_orders(self, path: Path) -> tuple[list, list]:
        silo = open_silo(f"sqlite:{path}", name="probe")
        self._open.append(silo)
        asset = silo.assets()[0].name
        return (
            [r["name"] for r in silo.iter_rows(asset)],
            list(silo.values(asset, "name")),
        )

    def test_rowid_table_with_a_primary_key_agrees(self):
        rows, values = self._both_orders(self._sqlite("CREATE TABLE t (name TEXT PRIMARY KEY, n TEXT)"))
        self.assertEqual(rows, EXPECTED)
        self.assertEqual(values, rows, msg="values() and iter_rows() disagreed")

    def test_rowid_table_without_a_primary_key_agrees(self):
        rows, values = self._both_orders(self._sqlite("CREATE TABLE t (name TEXT, n TEXT)", "u.sqlite"))
        self.assertEqual(rows, EXPECTED)
        self.assertEqual(values, rows)

    def test_without_rowid_table_still_reads(self):
        """No rowid exists here, so the ORDER BY must be omitted, not applied.

        Note the order is the PRIMARY KEY, not insertion: a WITHOUT ROWID
        table *is* its own index, so a scan returns sorted keys. That is
        fine — the property under test is that both read paths agree, not
        that either one matches insertion order.
        """
        path = self._sqlite(
            "CREATE TABLE t (name TEXT PRIMARY KEY, n TEXT) WITHOUT ROWID", "w.sqlite"
        )
        rows, values = self._both_orders(path)
        self.assertEqual(values, rows, msg="values() and iter_rows() disagreed")
        self.assertEqual(rows, sorted(EXPECTED), msg="a WITHOUT ROWID table scans by key")

    def test_the_check_would_have_caught_the_regression(self):
        """Prove the assertion is load-bearing: an index-ordered read differs."""
        path = self._sqlite("CREATE TABLE t (name TEXT PRIMARY KEY, n TEXT)", "i.sqlite")
        con = sqlite3.connect(path)
        try:
            # The projection SQLite used to answer `values()` with.
            indexed = [r[0] for r in con.execute('SELECT "name" FROM "t"')]
            scanned = [r[0] for r in con.execute('SELECT * FROM "t"')]
        finally:
            con.close()
        self.assertNotEqual(
            indexed,
            scanned,
            msg="SQLite no longer diverges here, so this test no longer proves anything; "
            "the divergence is a property of the query planner and may have changed",
        )


if __name__ == "__main__":
    unittest.main()