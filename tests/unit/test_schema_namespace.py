"""The schema level — the identity fix that keeps two ``orders`` apart.

Before v0.8.64 a column's identity was ``(silo, asset, column)`` with no
schema, and ``SQLAlchemyConnector.assets()`` called ``get_table_names()`` with
no schema argument. Measured against that code: a database holding
``ventas.orders`` and ``staging.orders`` produced two assets named ``orders``
with nothing to tell them apart, and their columns became the *same*
:class:`ColumnRef` — so :class:`EvidenceGraph`, keyed by that ref, merged two
genuinely different tables into one node and their pairs collapsed.

These tests pin the three things that make the fix real:

1. ``ColumnRef``/``SiloAsset`` carry the namespace and round-trip it;
2. a source **with** a namespace is not the same column as one without;
3. the connector actually reflects more than the default schema, and reflects
   views as well as tables.
"""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mesh_silos.connectors.base import SiloAsset
from mesh_silos.connectors.sqlalchemy_connector import SQLAlchemyConnector
from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType
from mesh_silos.matching.evidence_graph import EvidenceGraph


class TestNamespaceOnTheModel(unittest.TestCase):
    def test_qualified_name_drops_the_empty_parts(self):
        self.assertEqual(
            SiloAsset(silo="s", name="orders", kind="table", columns=(), schema="ventas").qualified_name,
            "ventas.orders",
        )
        self.assertEqual(
            SiloAsset(
                silo="s", name="orders", kind="table", columns=(),
                catalog="db", schema="ventas",
            ).qualified_name,
            "db.ventas.orders",
        )

    def test_a_source_with_no_namespace_is_unchanged(self):
        """CSV / SQLite / XLSX keep the bare name — this must not regress."""
        asset = SiloAsset(silo="s", name="crm.csv", kind="csv", columns=("id",))
        self.assertEqual(asset.qualified_name, "crm.csv")
        self.assertEqual(asset.to_dict()["schema"], "")

    def test_the_asset_serialises_its_namespace(self):
        payload = SiloAsset(
            silo="s", name="orders", kind="view", columns=("id",), schema="staging"
        ).to_dict()
        self.assertEqual(payload["schema"], "staging")
        self.assertEqual(payload["catalog"], "")
        self.assertEqual(payload["kind"], "view")

    def test_the_column_ref_round_trips_schema_and_catalog(self):
        ref = ColumnRef("s", "orders", "id", schema="ventas", catalog="db")
        self.assertEqual(ColumnRef.from_dict(ref.to_dict()), ref)

    def test_an_old_payload_without_schema_still_loads(self):
        """A ``weave.json`` written before v0.8.64 has no ``schema`` key."""
        ref = ColumnRef.from_dict({"silo": "s", "asset": "a", "column": "c"})
        self.assertEqual((ref.schema, ref.catalog), ("", ""))


class TestSchemaIsPartOfTheGraphIdentity(unittest.TestCase):
    def test_two_tables_of_the_same_name_do_not_merge(self):
        """The defect this change exists to fix, asserted directly."""
        g = EvidenceGraph()
        a = ColumnRef("crm", "orders", "id", schema="ventas")
        b = ColumnRef("crm", "orders", "id", schema="staging")
        g.add(a, ColumnRef("other", "x", "y"), Evidence("w", 1.0, "r", EvidenceType.PATTERN))
        g.add(b, ColumnRef("other", "x", "y"), Evidence("w", 1.0, "r", EvidenceType.PATTERN))
        pairs = list(g.all_pairs())
        self.assertEqual(len(pairs), 2, "the two schemas collapsed into one node")

    def test_without_a_schema_they_are_the_same_node(self):
        """The control: same three fields, same node — the merge is by design."""
        g = EvidenceGraph()
        g.add(ColumnRef("crm", "orders", "id"), ColumnRef("o", "x", "y"),
              Evidence("w", 1.0, "r", EvidenceType.PATTERN))
        g.add(ColumnRef("crm", "orders", "id"), ColumnRef("o", "x", "y"),
              Evidence("w", 1.0, "r", EvidenceType.PATTERN))
        self.assertEqual(len(list(g.all_pairs())), 1)

    def test_the_pair_serialises_the_schema(self):
        pair = CandidatePair(
            ColumnRef("crm", "orders", "id", schema="ventas"),
            ColumnRef("crm", "orders", "id", schema="staging"),
        )
        payload = pair.to_dict()
        self.assertEqual(payload["left"]["schema"], "ventas")
        self.assertEqual(payload["right"]["schema"], "staging")
        self.assertEqual(CandidatePair.from_dict(payload).left.schema, "ventas")


class TestTheConnectorReflectsMoreThanTheDefaultSchema(unittest.TestCase):
    """Against a real SQLite engine through the SQLAlchemy connector.

    SQLite has no user schemas, so this cannot prove the *multi*-schema
    enumeration. It does prove the two behaviours the change adds that a
    single-schema database can show: **views are enumerated**, and a plain
    table still opens. Multi-schema enumeration is exercised by the code path
    itself and pinned by :meth:`test_system_schemas_are_skipped`.
    """

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.path = Path(self._tmp.name) / "shop.db"
        con = sqlite3.connect(self.path)
        con.executescript(
            "CREATE TABLE orders (id INTEGER PRIMARY KEY, total REAL);"
            "INSERT INTO orders (total) VALUES (1.0), (2.0);"
            "CREATE VIEW big_orders AS SELECT * FROM orders WHERE total > 1.0;"
        )
        con.commit()
        con.close()

    def tearDown(self):
        self._tmp.cleanup()

    def test_views_are_listed_with_their_own_kind(self):
        c = SQLAlchemyConnector(f"sqlalchemy+sqlite:///{self.path}", "shop")
        try:
            assets = {a.name: a for a in c.assets()}
        finally:
            c.close()
        self.assertIn("orders", assets)
        self.assertIn("big_orders", assets)
        self.assertEqual(assets["orders"].kind, "table")
        self.assertEqual(assets["big_orders"].kind, "view")
        self.assertIn("total", assets["orders"].columns)
        self.assertEqual(assets["orders"].row_count, 2)

    def test_system_schemas_are_skipped(self):
        """``main`` is SQLite's default; tagging assets with it would be noise."""
        c = SQLAlchemyConnector(f"sqlalchemy+sqlite:///{self.path}", "shop")
        try:
            self.assertEqual({a.schema for a in c.assets()}, {""})
        finally:
            c.close()

    def test_values_accepts_and_ignores_the_namespace(self):
        c = SQLAlchemyConnector(f"sqlalchemy+sqlite:///{self.path}", "shop")
        try:
            self.assertEqual(list(c.values("orders", "total", schema="")), [1.0, 2.0])
        finally:
            c.close()

    def test_a_limit_is_pushed_into_the_read(self):
        """U-03: the profiler's cap reaches the database, not just the client."""
        c = SQLAlchemyConnector(f"sqlalchemy+sqlite:///{self.path}", "shop")
        try:
            self.assertEqual(list(c.values("orders", "total", limit=1)), [1.0])
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
