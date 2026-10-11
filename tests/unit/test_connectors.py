"""Unit tests for the connector layer."""

from __future__ import annotations

import csv
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from silos_mesh.connectors import open_silo, register
from silos_mesh.connectors.base import ReadOnlyError
from silos_mesh.connectors.csv_connector import CSVConnector
from silos_mesh.connectors.json_connector import JSONConnector
from silos_mesh.connectors.parquet_connector import ParquetConnector
from silos_mesh.connectors.sqlite_connector import SQLiteConnector


def _write_csv(rows: list[dict]) -> Path:
    fd, name = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    p = Path(name)
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return p


def _write_json(records: list[dict]) -> Path:
    fd, name = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    p = Path(name)
    p.write_text(json.dumps(records), encoding="utf-8")
    return p


def _write_parquet(rows: dict) -> Path:
    fd, name = tempfile.mkstemp(suffix=".parquet")
    os.close(fd)
    p = Path(name)
    table = pa.table(rows)
    pq.write_table(table, p)
    return p


def _write_sqlite(rows: list[dict], table: str = "t") -> Path:
    fd, name = tempfile.mkstemp(suffix=".sqlite")
    os.close(fd)
    p = Path(name)
    p.unlink()
    conn = sqlite3.connect(p)
    cols = list(rows[0].keys())
    conn.execute(f'CREATE TABLE "{table}" ({", ".join(f"{c} TEXT" for c in cols)})')
    for r in rows:
        conn.execute(
            f'INSERT INTO "{table}" VALUES ({", ".join("?" for _ in cols)})',
            [r[c] for c in cols],
        )
    conn.commit()
    conn.close()
    return p


class _Base(unittest.TestCase):
    """Common teardown that closes any open connector and unlinks the
    backing file. Subclasses set ``self.path`` and ``self.connectors``."""

    def tearDown(self) -> None:
        for c in getattr(self, "connectors", []):
            try:
                c.close()
            except Exception:
                pass
        p = getattr(self, "path", None)
        if p is not None:
            Path(p).unlink(missing_ok=True)


class TestCSVConnector(_Base):

    def setUp(self) -> None:
        self.path = _write_csv([
            {"email": "a@b.com", "phone": "+34123456789", "name": "Ana"},
            {"email": "c@d.com", "phone": "+34123456780", "name": "Bruno"},
        ])
        self.connectors = []

    def test_assets(self):
        c = CSVConnector(str(self.path), "csv_silo")
        self.connectors.append(c)
        a = c.assets()
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0].kind, "csv")
        self.assertEqual(a[0].row_count, 2)
        self.assertEqual(set(a[0].columns), {"email", "phone", "name"})

    def test_iter_rows(self):
        c = CSVConnector(str(self.path), "csv_silo")
        self.connectors.append(c)
        rows = list(c.iter_rows(c.assets()[0].name))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["email"], "a@b.com")

    def test_values(self):
        c = CSVConnector(str(self.path), "csv_silo")
        self.connectors.append(c)
        values = list(c.values(self.path.name, "email"))
        self.assertEqual(values, ["a@b.com", "c@d.com"])


class TestJSONConnector(_Base):

    def setUp(self) -> None:
        self.path = _write_json([
            {"subject_id": "KYC-1", "doc_number": "12345678Z", "email_contact": "a@b.com"},
            {"subject_id": "KYC-2", "doc_number": "87654321X", "email_contact": "c@d.com"},
        ])
        self.connectors = []

    def test_records(self):
        c = JSONConnector(str(self.path), "kyc")
        self.connectors.append(c)
        rows = list(c.iter_rows("ignored"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["doc_number"], "87654321X")

    def test_wrapped_records(self):
        fd, name = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        wrapped = Path(name)
        wrapped.write_text(
            json.dumps({"records": [{"a": 1}, {"a": 2}]}),
            encoding="utf-8",
        )
        try:
            c = JSONConnector(str(wrapped), "wrapped")
            self.connectors.append(c)
            rows = list(c.iter_rows("ignored"))
            self.assertEqual([r["a"] for r in rows], [1, 2])
        finally:
            wrapped.unlink(missing_ok=True)

    def test_values(self):
        c = JSONConnector(str(self.path), "kyc")
        self.connectors.append(c)
        values = list(c.values("ignored", "email_contact"))
        self.assertEqual(values, ["a@b.com", "c@d.com"])


class TestParquetConnector(_Base):

    def setUp(self) -> None:
        self.path = _write_parquet({
            "iban": ["ES7600000000000000000001", "ES7600000000000000000002"],
            "balance_eur": [100.50, 200.75],
        })
        self.connectors = []

    def test_iter_rows(self):
        c = ParquetConnector(str(self.path), "accounts")
        self.connectors.append(c)
        rows = list(c.iter_rows("ignored"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["iban"], "ES7600000000000000000001")

    def test_values(self):
        c = ParquetConnector(str(self.path), "accounts")
        self.connectors.append(c)
        values = list(c.values("ignored", "balance_eur"))
        self.assertEqual(values, [100.50, 200.75])


class TestSQLiteConnector(_Base):

    def setUp(self) -> None:
        self.path = _write_sqlite([
            {"dni": "12345678Z", "email": "a@b.com"},
            {"dni": "87654321X", "email": "c@d.com"},
        ], table="customers")
        self.connectors = []

    def test_assets(self):
        c = SQLiteConnector(str(self.path), "bank_es")
        self.connectors.append(c)
        a = c.assets()
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0].name, "customers")
        self.assertEqual(a[0].row_count, 2)
        self.assertEqual(set(a[0].columns), {"dni", "email"})

    def test_values(self):
        c = SQLiteConnector(str(self.path), "bank_es")
        self.connectors.append(c)
        values = list(c.values("customers", "email"))
        self.assertEqual(values, ["a@b.com", "c@d.com"])

    def test_a_hostile_asset_name_cannot_execute_sql(self):
        """An injected statement in the name never runs.

        Before v0.8.40 this asserted a ``ValueError`` — the *mechanism*
        (a reject-list). The property that matters is that the injected
        statement did not execute, and it must hold whichever mechanism is
        in place, so the assertion is now the property: the hostile name
        is one quoted identifier, resolves to no table, and the table the
        payload names is untouched.
        """
        c = SQLiteConnector(str(self.path), "bank_es")
        self.connectors.append(c)
        with self.assertRaises(Exception):
            list(c.values("customers; DROP TABLE customers", "email"))
        # The real table survived, with its data.
        self.assertEqual(list(c.values("customers", "email")), ["a@b.com", "c@d.com"])

    def test_reads_a_table_whose_name_contains_a_space(self):
        """A real name found in the wild: Northwind's ``Order Details``.

        v0.8.40: the connector used to *skip* any table whose name was
        outside ``[A-Za-z0-9_]``, so this table vanished from the weave
        with only a log line. It is now quoted — what the SQL standard
        provides for such a name — so the operator gets their data.
        """
        p = _write_sqlite(
            [{"OrderID": "1", "Product": "Chai"}, {"OrderID": "2", "Product": "Chang"}],
            table="Order Details",
        )
        c = SQLiteConnector(str(p), "nw")
        try:
            assets = {a.name: a for a in c.assets()}
            self.assertIn("Order Details", assets)
            self.assertEqual(assets["Order Details"].row_count, 2)
            self.assertEqual(set(assets["Order Details"].columns), {"OrderID", "Product"})
            self.assertEqual(list(c.values("Order Details", "Product")), ["Chai", "Chang"])
        finally:
            c.close()
            Path(p).unlink(missing_ok=True)


class TestRegistry(unittest.TestCase):

    def test_known_schemes_include_core(self):
        # Importing any connector registers its scheme.
        from silos_mesh.connectors import (  # noqa
            csv_connector, json_connector, parquet_connector, sqlite_connector,
        )
        from silos_mesh.connectors.registry import known_schemes
        schemes = set(known_schemes())
        self.assertIn("sqlite", schemes)
        self.assertIn("csv", schemes)
        self.assertIn("json", schemes)
        self.assertIn("parquet", schemes)

    def test_open_silo_by_extension(self):
        p = _write_csv([{"a": "1", "b": "2"}])
        try:
            c = open_silo(str(p))
            try:
                self.assertEqual(len(c.assets()), 1)
            finally:
                c.close()
        finally:
            p.unlink(missing_ok=True)

    def test_open_silo_unknown_scheme(self):
        with self.assertRaises(ValueError):
            open_silo("x:///nope.unknown_extension")

    def test_sqlalchemy_dialect_plus_driver_scheme_routes_to_sqlalchemy(self):
        """v0.8.46: the documented ``sqlalchemy+<dialect>+<driver>`` form routes.

        The connector docstring advertises ``sqlalchemy+mysql+pymysql://``
        and ``sqlalchemy+postgresql+psycopg://``; the connector strips only
        the ``sqlalchemy+`` prefix, so the form was fine *at the connector*.
        But ``open_silo`` matched the scheme exactly and only knew
        ``sqlalchemy+<dialect>``, so following the docstring raised
        ``ValueError: No connector registered`` — and an operator with
        ``pymysql`` but not ``mysqlclient`` could not reach MySQL at all.

        This asserts the **routing** only — that any ``sqlalchemy+…`` scheme
        reaches the SQLAlchemy factory — by swapping the factory for a
        sentinel. It deliberately does NOT build an engine: doing so imports
        the DBAPI, and the first version of this test then failed inside the
        Docker image (no ``pymysql`` there) while passing on a host that had
        it. A test whose result depends on which drivers are installed
        measures the machine, not the code.
        """
        import silos_mesh.connectors  # noqa: F401 - side effect: registers
        from silos_mesh.connectors import registry as reg

        sentinel = object()
        seen: list[tuple[str, str]] = []
        original = reg._REGISTRY["sqlalchemy"]

        def _spy(uri: str, name: str):
            seen.append((uri, name))
            return sentinel

        reg._REGISTRY["sqlalchemy"] = _spy
        try:
            # A driver that need not be installed: the point is the scheme.
            got = open_silo("sqlalchemy+mysql+pymysql://u:p@127.0.0.1:1/db", "demo")
        finally:
            reg._REGISTRY["sqlalchemy"] = original

        self.assertIs(got, sentinel, "the sqlalchemy+<dialect>+<driver> form did not route")
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], "sqlalchemy+mysql+pymysql://u:p@127.0.0.1:1/db")
        self.assertEqual(seen[0][1], "demo")

    def test_open_silo_windows_path(self):
        """A Windows absolute path must NOT be parsed as scheme ``c``."""
        p = _write_csv([{"a": "1"}])
        try:
            c = open_silo(str(p))
            try:
                self.assertEqual(len(c.assets()), 1)
            finally:
                c.close()
        finally:
            p.unlink(missing_ok=True)


class TestReadOnlyContract(unittest.TestCase):
    """The connector protocol must not expose write methods."""

    def test_no_write_methods(self):
        from silos_mesh.connectors.base import Connector
        forbidden = {"write", "insert", "update", "delete", "execute", "commit"}
        for name in forbidden:
            self.assertFalse(
                hasattr(Connector, name),
                f"Connector protocol leaks write method {name!r}",
            )


if __name__ == "__main__":
    unittest.main()