"""A table's schema facts are read once per connection, not once per column.

The read path used to issue four SQL statements per column where the data
needs one: ``values()`` ran its own ``PRAGMA table_info`` for a per-*table*
fact, and ``_natural_order()`` re-read ``sqlite_master`` **and**
``PRAGMA table_info`` again on every call. Measured on the warehouse fixture,
that was 4.25 statements per column in the weave — 102 002 statements to
profile 24 000 columns.

``tools/_measure_weave_budget.py --statements`` gates the aggregate. This
module pins the *mechanism*, so a future change that reintroduces a per-column
query fails here with a name attached rather than only as an unexplained rise
in a warehouse-level count.

Counting is done with ``sqlite3.Connection.set_trace_callback`` rather than by
patching ``execute``: the callback fires for every statement SQLite actually
runs, and ``sqlite3.Cursor.execute`` is an immutable C slot that cannot be
patched at all (measured: ``TypeError: cannot set 'execute' attribute of
immutable type``).
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from mesh_silos.connectors import open_silo

_DDL = "CREATE TABLE t (id INTEGER PRIMARY KEY, a TEXT, b TEXT, c TEXT)"


class _ConnectorWithTrace:
    """An open silo plus a list of every statement it runs."""

    def __init__(self, path: Path, name: str = "silo") -> None:
        self.connector = open_silo(f"sqlite:{path}", name=name)
        self.statements: list[str] = []
        # ``private`` on purpose and only in a test: the trace callback is the
        # one hook SQLite offers that sees every statement without the product
        # having to expose a counter for it.
        self.connector._conn.set_trace_callback(self.statements.append)

    def __enter__(self) -> "_ConnectorWithTrace":
        return self

    def __exit__(self, *exc: object) -> bool:
        self.connector.close()
        return False

    def count_of(self, predicate) -> int:
        return sum(1 for s in self.statements if predicate(s))

    def pragmas(self) -> int:
        return self.count_of(lambda s: s.upper().startswith("PRAGMA TABLE_INFO"))

    def masters(self) -> int:
        """The *DDL* lookup only, not ``assets()``'s table enumeration.

        Both read ``sqlite_master``; counting the strings naively made this
        predicate report 2 for one schema read, because the enumeration is a
        ``sqlite_master`` query too.
        """
        return self.count_of(lambda s: "sql FROM sqlite_master" in s)

    def selects(self) -> int:
        """Column reads: ``SELECT "<col>" FROM "<table>"``.

        Matched on the quoted column so neither ``SELECT COUNT(*)`` nor the
        two ``sqlite_master`` queries are counted -- all three appear in this
        trace and all three are a different kind of statement.
        """
        return self.count_of(lambda s: s.startswith('SELECT "'))

    def counts(self) -> int:
        return self.count_of(lambda s: "COUNT(" in s.upper())


class TestSchemaIsReadOncePerConnection(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mesh_silos_schema_cache_")
        self.root = Path(self._tmp.name)
        self.db = self.root / "t.sqlite"
        con = sqlite3.connect(self.db)
        con.execute(_DDL)
        con.executemany(
            "INSERT INTO t (id, a, b, c) VALUES (?, ?, ?, ?)",
            [(i, f"a{i}", f"b{i}", f"c{i}") for i in range(5)],
        )
        con.commit()
        con.close()

    def tearDown(self):
        self._tmp.cleanup()

    def test_three_columns_issue_one_schema_read_each(self):
        with _ConnectorWithTrace(self.db) as traced:
            traced.connector.assets()
            for column in ("a", "b", "c"):
                list(traced.connector.values("t", column))

            self.assertEqual(
                traced.pragmas(), 1,
                msg=f"expected one PRAGMA table_info for the table, saw "
                    f"{traced.pragmas()}: {traced.statements}",
            )
            self.assertEqual(
                traced.masters(), 1,
                msg=f"expected one sqlite_master read for the table, saw "
                    f"{traced.masters()}: {traced.statements}",
            )
            # One SELECT per column, plus the COUNT(*) `assets()` runs.
            self.assertEqual(
                traced.selects(), 3,
                msg=f"expected one SELECT per column, saw {traced.selects()}: "
                    f"{traced.statements}",
            )

    def test_a_second_pass_over_the_same_table_reads_no_schema(self):
        with _ConnectorWithTrace(self.db) as traced:
            list(traced.connector.values("t", "a"))
            after_first = (traced.pragmas(), traced.masters())
            list(traced.connector.values("t", "a"))
            list(traced.connector.values("t", "a"))
            self.assertEqual(
                (traced.pragmas(), traced.masters()), after_first,
                msg="the schema was read again on a later column of the same "
                    f"table: {traced.statements}",
            )
            self.assertEqual(traced.selects(), 3)

    def test_assets_and_values_share_the_same_entry(self):
        """``assets()`` populates the cache ``values()`` then uses."""
        with _ConnectorWithTrace(self.db) as traced:
            traced.connector.assets()
            self.assertEqual(traced.pragmas(), 1)
            list(traced.connector.values("t", "b"))
            self.assertEqual(
                traced.pragmas(), 1,
                msg="values() re-read a schema assets() had already read",
            )

    def test_a_missing_column_still_raises(self):
        """Caching must not turn a schema error into a silent empty read."""
        from mesh_silos.connectors.resilience import SchemaError

        with _ConnectorWithTrace(self.db) as traced:
            with self.assertRaises(SchemaError):
                list(traced.connector.values("t", "nope"))


class TestCachedOrderStillAgrees(unittest.TestCase):
    """The cache must preserve the property `_natural_order` exists for."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mesh_silos_schema_order_")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_values_and_iter_rows_agree_with_a_primary_key(self):
        path = self.root / "pk.sqlite"
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE t (k TEXT PRIMARY KEY, v TEXT)")
        inserted = [("zeta", "1"), ("alpha", "2"), ("mu", "3"), ("beta", "4")]
        con.executemany("INSERT INTO t VALUES (?, ?)", inserted)
        con.commit()
        con.close()

        with _ConnectorWithTrace(path) as traced:
            rows = [r["k"] for r in traced.connector.iter_rows("t")]
            values = list(traced.connector.values("t", "k"))
        self.assertEqual(
            values, rows,
            msg="values() and iter_rows() disagreed on row order once the "
                "order clause was cached",
        )
        # The reference is a table scan, i.e. insertion order.
        self.assertEqual(rows, [k for k, _ in inserted])

    def test_a_without_rowid_table_needs_no_order_clause(self):
        path = self.root / "norowid.sqlite"
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE t (k TEXT PRIMARY KEY, v TEXT) WITHOUT ROWID")
        con.executemany("INSERT INTO t VALUES (?, ?)", [("zeta", "1"), ("alpha", "2")])
        con.commit()
        con.close()

        with _ConnectorWithTrace(path) as traced:
            list(traced.connector.values("t", "k"))
            order_clauses = [
                s for s in traced.statements if "ORDER BY ROWID" in s.upper()
            ]
        self.assertEqual(
            order_clauses, [],
            msg="an ORDER BY rowid reached a WITHOUT ROWID table, which has no "
                f"rowid: {order_clauses}",
        )


if __name__ == "__main__":
    unittest.main()
