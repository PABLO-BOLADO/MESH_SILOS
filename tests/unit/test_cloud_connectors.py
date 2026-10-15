"""Cloud warehouse connectors — tested against fake cursors, no cloud.

Honesty audit (read this before trusting a green run)
-----------------------------------------------------
Nothing in this file talks to Snowflake, BigQuery or Databricks. None of
those drivers are installed on this host and no warehouse exists, so
these tests assert exactly two things and no more:

1. **Statement composition** — that each metadata method emits the
   statement its comments claim (``SHOW TABLES``, ``DESCRIBE TABLE``,
   ``SELECT COUNT(*)``), and that every identifier is validated *before*
   it is interpolated. This is fully verifiable with a recording fake
   cursor, because the guard's job is to run before ``execute``.
2. **Degradation** — that a missing driver produces an actionable
   ``SystemExit`` instead of an import crash.

What is **not** proven here, and cannot be on this host:
* that Snowflake accepts ``SHOW TABLES IN SCHEMA IDENTIFIER(?)`` with a
  qmark parameter — that call shape can only be validated against the
  real driver;
* the exact row layout of ``SHOW TABLES`` / ``DESCRIBE TABLE`` /
  ``cur.tables()`` responses (column indexes 1 and 0 are assumed from
  the code, not observed);
* any auth path, network behaviour, row streaming or paging.

Tests that genuinely need a driver skip with an explicit reason rather
than passing in false; see ``TestMissingDriverContract``.
"""

from __future__ import annotations

import importlib.util
import logging
import unittest

from mesh_silos.connectors.cloud import (
    BigQueryConnector,
    CloudConnectorBase,
    DatabricksConnector,
    SnowflakeConnector,
)

#: Identifier carrying a double quote and a statement terminator. Every
#: warehouse connector receives table names from a remote catalog, so
#: this is the untrusted-input case that matters.
HOSTILE = 'evil" ; DROP TABLE users; --'


# ---------------------------------------------------------------------------
# Recording fakes. They capture the SQL the connector emits; that is the
# whole point of the exercise.
# ---------------------------------------------------------------------------


class FakeCursor:
    """Records every call; serves canned rows based on the statement."""

    def __init__(self, tables, columns, count, batches=()):
        # NB: not ``self.tables`` — that would shadow the ``tables()``
        # metadata method Databricks calls.
        self.table_names = list(tables)
        self.column_names = list(columns)
        self.count = count
        self.batches = list(batches)
        self.executed: list[str] = []
        self.metadata_calls: list[tuple] = []
        self._served = False
        self._last = ""

    # -- SQLAPI ----------------------------------------------------------
    def execute(self, sql, parameters=None):
        self.executed.append(sql)
        self._last = sql.strip().upper()
        self._served = False

    def _metadata_rows(self):
        if self._last == "TABLES-API":
            return [type("R", (), {"TABLE_NAME": t})() for t in self.table_names]
        if self._last == "COLUMNS-API":
            return [type("R", (), {"COLUMN_NAME": c})() for c in self.column_names]
        return None

    def fetchall(self):
        meta = self._metadata_rows()
        if meta is not None:
            return meta
        if self._last.startswith("SHOW"):
            return [(t, t.upper(), "N", 1) for t in self.table_names]
        if self._last.startswith("DESCRIBE"):
            return [(c, "TEXT", 1, 1, None, None) for c in self.column_names]
        return []

    def fetchone(self):
        return (self.count,)

    def fetchmany(self, size):
        if self._served:
            return []
        self._served = True
        return self.batches

    # -- driver metadata APIs (Databricks) --------------------------------
    def tables(self, schema_name=None):
        self.metadata_calls.append(("tables", schema_name))
        self._last = "TABLES-API"
        return self

    def columns(self, schema_name=None, table_name=None):
        self.metadata_calls.append(("columns", schema_name, table_name))
        self._last = "COLUMNS-API"
        return self


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor
        self.database = "DB"
        self.schema = "PUBLIC"
        self.closed = False

    def cursor(self):
        return self._cursor

    def close(self):
        self.closed = True


class SnowflakeWithFake(SnowflakeConnector):
    def _open(self):
        self.cursor = FakeCursor(["CUSTOMERS", "ORDERS"], ["ID", "NAME"], 7)
        self.conn = FakeConnection(self.cursor)
        return self.conn


class DatabricksWithFake(DatabricksConnector):
    def _open(self):
        self.cursor = FakeCursor(["customers", "orders"], ["id", "name"], 7)
        self.conn = FakeConnection(self.cursor)
        return self.conn


class FakeBigQueryJob:
    """Yields one row, the way the real ``QueryJob.result()`` does.

    It deliberately has **no** ``to_dataframe``: ``_count_of`` used to
    read the count through ``result().to_dataframe().iloc[0, 0]``,
    which on the real client requires pandas *and* db-dtypes —
    neither of which MESH_SILOS depends on. See
    ``test_count_does_not_go_through_pandas``.
    """

    def __init__(self, value):
        self._value = value

    def result(self):
        return self

    def __iter__(self):
        return iter([(self._value,)])


class FakeBigQueryClient:
    def __init__(self):
        self.queries: list[str] = []
        self.get_table_refs: list[str] = []

    def list_tables(self, dataset):
        return [type("T", (), {"table_id": t})() for t in ("customers", "orders")]

    def get_table(self, ref):
        self.get_table_refs.append(ref)
        return type("T", (), {"schema": [type("S", (), {"name": c})() for c in ("id", "name")]})()

    def query(self, sql):
        self.queries.append(sql)
        return FakeBigQueryJob(7)


class BigQueryWithFake(BigQueryConnector):
    def _open(self):
        self.client = FakeBigQueryClient()
        self._dataset = "ds"
        return self.client


# ---------------------------------------------------------------------------


class TestSnowflakeStatements(unittest.TestCase):
    """Snowflake talks SQL, so it needs a real guard on every verb."""

    def setUp(self):
        self.c = SnowflakeWithFake("snowflake://u@acct/db/schema", "sf")
        self.cursor = self.c.cursor

    def test_list_tables_uses_show_tables(self):
        self.assertEqual(self.c._list_tables(), ["CUSTOMERS", "ORDERS"])
        self.assertTrue(
            self.cursor.executed[-1].upper().startswith("SHOW TABLES"),
            self.cursor.executed[-1],
        )

    def test_columns_uses_describe_table(self):
        self.assertEqual(self.c._columns_of("CUSTOMERS"), ["ID", "NAME"])
        self.assertEqual(self.cursor.executed[-1], 'DESCRIBE TABLE "CUSTOMERS"')

    def test_count_uses_select_count(self):
        self.assertEqual(self.c._count_of("CUSTOMERS"), 7)
        self.assertEqual(self.cursor.executed[-1], 'SELECT COUNT(*) FROM "CUSTOMERS"')

    def test_hostile_identifier_is_refused_before_any_sql(self):
        """The guard must sit in front of ``execute``, not after it."""
        for method in (self.c._columns_of, self.c._count_of):
            with self.subTest(method=method.__name__):
                before = len(self.cursor.executed)
                with self.assertRaises(ValueError):
                    method(HOSTILE)
                self.assertEqual(
                    len(self.cursor.executed), before,
                    "a statement was sent to the warehouse before validation",
                )

    def test_iter_rows_refuses_a_hostile_asset(self):
        with self.assertRaises(ValueError):
            list(self.c.iter_rows(HOSTILE))
        self.assertEqual(self.cursor.executed, [])


class TestDatabricksStatements(unittest.TestCase):
    """Databricks: metadata via the driver API, counts via SQL.

    ``_count_of`` used to interpolate the table name with no quoting and
    no validation at all — the most direct injection of the three.
    """

    def setUp(self):
        self.c = DatabricksWithFake("databricks://tok@host/sql/1.0/warehouses/x", "dbx")
        self.cursor = self.c.cursor

    def test_list_tables_uses_the_metadata_api_not_sql(self):
        self.assertEqual(self.c._list_tables(), ["customers", "orders"])
        self.assertEqual(self.cursor.executed, [], "catalog listing must not be SQL")
        self.assertIn(("tables", "default"), self.cursor.metadata_calls)

    def test_columns_uses_the_metadata_api_not_sql(self):
        self.assertEqual(self.c._columns_of("customers"), ["id", "name"])
        self.assertEqual(self.cursor.executed, [], "column listing must not be SQL")
        self.assertIn(("columns", "default", "customers"), self.cursor.metadata_calls)

    def test_count_uses_select_count(self):
        self.assertEqual(self.c._count_of("customers"), 7)
        self.assertEqual(self.cursor.executed[-1], "SELECT COUNT(*) FROM customers")

    def test_count_refuses_a_hostile_identifier_before_any_sql(self):
        """Regression for the unquoted, unvalidated ``SELECT COUNT(*)``."""
        for payload in (HOSTILE, "customers; DROP TABLE users", 'a"b', ""):
            with self.subTest(payload=payload):
                before = len(self.cursor.executed)
                with self.assertRaises(ValueError):
                    self.c._count_of(payload)
                self.assertEqual(len(self.cursor.executed), before)


class TestBigQueryStatements(unittest.TestCase):
    """BigQuery's *metadata* is SDK-only, but ``_count_of`` emits SQL."""

    def setUp(self):
        self.c = BigQueryWithFake("bigquery://project/ds", "bq")
        self.client = self.c.client

    def test_list_tables_and_columns_use_the_sdk_not_sql(self):
        self.assertEqual(self.c._list_tables(), ["customers", "orders"])
        self.assertEqual(self.c._columns_of("customers"), ["id", "name"])
        self.assertEqual(self.client.get_table_refs, ["ds.customers"])
        self.assertEqual(
            self.client.queries, [],
            "schema discovery must go through the SDK, not a SQL string",
        )

    def test_count_refuses_a_backtick_escape_before_any_sql(self):
        """Regression: a backtick closed the identifier and appended SQL.

        ``_count_of`` builds ``SELECT COUNT(*) FROM `ds.<table>```, so a
        catalog-supplied name could break out of the backticks.
        """
        for payload in ("x` , (SELECT 1)) -- ", HOSTILE, "a b"):
            with self.subTest(payload=payload):
                before = len(self.client.queries)
                with self.assertRaises(ValueError):
                    self.c._count_of(payload)
                self.assertEqual(
                    len(self.client.queries), before,
                    "a query string was sent to BigQuery before validation",
                )

    def test_count_still_works_for_a_legitimate_name(self):
        self.assertEqual(self.c._count_of("customers"), 7)
        self.assertEqual(
            self.client.queries[-1], "SELECT COUNT(*) FROM `ds.customers`"
        )


class TestAssetsSkipsHostileTables(unittest.TestCase):
    """One unreadable table must not cost the operator the whole silo."""

    def test_assets_skips_and_logs_the_hostile_table(self):
        c = SnowflakeWithFake("snowflake://u@acct/db/schema", "sf")
        c._list_tables = lambda: ["CUSTOMERS", HOSTILE]

        with self.assertLogs("mesh_silos.connectors.cloud", level=logging.WARNING) as cap:
            assets = c.assets()

        self.assertEqual([a.name for a in assets], ["CUSTOMERS"])
        joined = "\n".join(cap.output)
        self.assertIn("skipping table", joined)
        self.assertIn("evil", joined)

    def test_bigquery_silo_survives_a_hostile_catalog_entry(self):
        c = BigQueryWithFake("bigquery://project/ds", "bq")
        c._list_tables = lambda: ["customers", HOSTILE]

        with self.assertLogs("mesh_silos.connectors.cloud", level=logging.WARNING):
            assets = c.assets()

        self.assertEqual([a.name for a in assets], ["customers"])
        self.assertEqual(assets[0].row_count, 7)

    def test_a_skip_does_not_hide_the_other_tables(self):
        c = SnowflakeWithFake("snowflake://u@acct/db/schema", "sf")
        assets = c.assets()
        self.assertEqual(
            {a.name for a in assets}, {"CUSTOMERS", "ORDERS"},
        )
        self.assertEqual(assets[0].row_count, 7)


class TestStreaming(unittest.TestCase):
    """``_execute`` yields rows, and the base class must map them properly.

    It used to zip every *batch* against an empty module-level tuple, so
    each batch came back as one dict with no data — a warehouse table
    silently profiled as a column of nothing.
    """

    def test_iter_rows_maps_each_row_to_the_column_names(self):
        c = SnowflakeWithFake("snowflake://u@acct/db/schema", "sf")
        c._columns_of = lambda t: ["ID", "NAME"]
        c._execute = lambda sql, : iter([(1, "Ada"), (2, "Grace")])
        self.assertEqual(
            list(c.iter_rows("CUSTOMERS")),
            [{"ID": 1, "NAME": "Ada"}, {"ID": 2, "NAME": "Grace"}],
        )

    def test_iter_rows_through_the_connectors_own_execute_loop(self):
        """A multi-row batch must yield one dict per row, not one per batch."""
        c = SnowflakeWithFake("snowflake://u@acct/db/schema", "sf")
        c.cursor.batches = [(1, "Ada"), (2, "Grace")]
        self.assertEqual(
            list(c.iter_rows("CUSTOMERS")),
            [{"ID": 1, "NAME": "Ada"}, {"ID": 2, "NAME": "Grace"}],
        )

    def test_values_yields_the_first_column_of_every_row(self):
        c = SnowflakeWithFake("snowflake://u@acct/db/schema", "sf")
        c._execute = lambda sql, : iter([(1,), (2,)])
        self.assertEqual(list(c.values("CUSTOMERS", "ID")), [1, 2])

    def test_values_through_the_connectors_own_execute_loop(self):
        c = SnowflakeWithFake("snowflake://u@acct/db/schema", "sf")
        c.cursor.batches = [(10.5,), (99.9,)]
        self.assertEqual(list(c.values("ORDERS", "TOTAL")), [10.5, 99.9])

    def test_values_refuses_a_hostile_column(self):
        c = SnowflakeWithFake("snowflake://u@acct/db/schema", "sf")
        with self.assertRaises(ValueError):
            list(c.values("CUSTOMERS", HOSTILE))


class TestMissingDriverContract(unittest.TestCase):
    """A warehouse driver that is not installed must fail legibly."""

    @staticmethod
    def _installed(*dotted: str) -> bool:
        """``find_spec`` raises when a parent package is missing."""
        for name in dotted:
            try:
                if importlib.util.find_spec(name) is None:
                    return False
            except (ImportError, ValueError):
                return False
        return True

    def test_snowflake_without_the_driver_exits_with_a_message(self):
        if self._installed("snowflake"):
            self.skipTest(
                "snowflake-connector-python IS installed on this host, so the "
                "missing-driver message cannot be observed"
            )
        with self.assertRaises(SystemExit) as ctx:
            SnowflakeConnector("snowflake://u@acct/db/s", "x")
        self.assertIn("snowflake-connector-python", str(ctx.exception))

    def test_bigquery_without_the_driver_exits_with_a_message(self):
        if self._installed("google", "google.cloud", "google.cloud.bigquery"):
            self.skipTest(
                "google-cloud-bigquery IS installed on this host, so the "
                "missing-driver message cannot be observed"
            )
        with self.assertRaises(SystemExit) as ctx:
            BigQueryConnector("bigquery://project/ds", "x")
        self.assertIn("google-cloud-bigquery", str(ctx.exception))

    def test_databricks_without_the_driver_exits_with_a_message(self):
        if self._installed("databricks"):
            self.skipTest(
                "databricks-sql-connector IS installed on this host, so the "
                "missing-driver message cannot be observed"
            )
        with self.assertRaises(SystemExit) as ctx:
            DatabricksConnector("databricks://tok@host/sql/1.0/warehouses/x", "x")
        self.assertIn("databricks-sql-connector", str(ctx.exception))


class TestRegistration(unittest.TestCase):
    def test_warehouse_schemes_are_registered(self):
        from mesh_silos.connectors.registry import known_schemes

        schemes = set(known_schemes())
        for expected in ("snowflake", "bigquery", "databricks"):
            self.assertIn(expected, schemes)

    def test_base_class_refuses_to_be_used_directly(self):
        base = CloudConnectorBase.__new__(CloudConnectorBase)
        with self.assertRaises(NotImplementedError):
            base._list_tables()
        with self.assertRaises(NotImplementedError):
            base._columns_of("t")
        with self.assertRaises(NotImplementedError):
            base._execute("SELECT 1")
        self.assertEqual(base._count_of("t"), -1)


if __name__ == "__main__":
    unittest.main()