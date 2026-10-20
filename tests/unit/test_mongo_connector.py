"""The MongoDB connector — a real connector, exercised through a fake client.

MongoDB is not SQL, so it could not ride the SQLAlchemy connector; before this
one existed, ``mongodb://`` was not a scheme at all. ``pymongo`` is an optional
dependency, so the connector is driven here with a fake ``pymongo`` module
injected into ``sys.modules`` — the same approach the cloud connectors' tests
use, and the same code path (the ``import pymongo`` inside ``__init__``), so a
rename in ``__init__`` is caught here.
"""

from __future__ import annotations

import sys
import types
import unittest

from mesh_silos.connectors.mongo_connector import MongoConnector, _flatten, _value_at


class _Cursor(list):
    def limit(self, n):
        return _Cursor(self[:n])


class _Collection:
    def __init__(self, docs):
        self._docs = docs

    def find(self, filt=None, projection=None, limit=None):
        # ``projection`` is accepted and ignored: a real server prunes the
        # document but *keeps its shape* (``{"customer.nif": 1}`` returns
        # ``{"customer": {"nif": ...}}``), and the connector navigates that
        # shape. Returning the whole document is the faithful-enough stand-in;
        # returning a flat ``{"customer.nif": ...}`` key would test a document
        # a real server never sends.
        rows = [dict(d) for d in self._docs]
        if limit is not None:
            rows = rows[:limit]
        return _Cursor(rows)

    def estimated_document_count(self):
        return len(self._docs)


class _Database:
    def __init__(self, colls):
        self._colls = colls

    def list_collection_names(self):
        return list(self._colls)

    def __getitem__(self, name):
        return self._colls[name]


class _Client:
    instances: list["_Client"] = []

    def __init__(self, uri, connect=True):
        self.uri = uri
        self.connect = connect
        self.closed = False
        self._dbs = {
            "shop": _Database(
                {
                    "orders": _Collection(
                        [
                            {
                                "_id": 1,
                                "total": 10.0,
                                "customer": {"name": "Ana", "nif": "12345678Z"},
                                "tags": ["vip", "eu"],
                                "items": [{"sku": "A1", "qty": 2}],
                            },
                            {
                                "_id": 2,
                                "total": 4.5,
                                "customer": {"name": "Luis"},
                            },
                        ]
                    ),
                    "system.profile": _Collection([{"op": "query"}]),
                }
            ),
            "admin": _Database({"users": _Collection([{"u": "x"}])}),
        }
        _Client.instances.append(self)

    def __getitem__(self, name):
        return self._dbs[name]

    def list_database_names(self):
        return list(self._dbs)

    def close(self):
        self.closed = True


class _FakePymongo(types.ModuleType):
    MongoClient = _Client


def _install_fake() -> None:
    sys.modules["pymongo"] = _FakePymongo("pymongo")


def _remove_fake() -> None:
    sys.modules.pop("pymongo", None)


class TestRegistration(unittest.TestCase):
    def test_both_schemes_are_registered(self):
        from mesh_silos.connectors import registered_schemes

        self.assertIn("mongodb", registered_schemes())
        self.assertIn("mongo", registered_schemes())


class TestFlatten(unittest.TestCase):
    def test_nested_documents_become_dotted_paths(self):
        paths = {p for p, _ in _flatten({"a": {"b": {"c": 1}}})}
        self.assertEqual(paths, {"a.b.c"})

    def test_an_array_is_one_field_not_one_per_index(self):
        paths = {p for p, _ in _flatten({"tags": ["x", "y", "z"]})}
        self.assertEqual(paths, {"tags"})

    def test_an_array_of_documents_flattens_its_shape(self):
        paths = {p for p, _ in _flatten({"items": [{"sku": "A", "qty": 1}]})}
        self.assertEqual(paths, {"items", "items.sku", "items.qty"})

    def test_value_at_follows_a_dotted_path(self):
        self.assertEqual(_value_at({"a": {"b": 3}}, "a.b"), 3)
        self.assertIsNone(_value_at({"a": 1}, "a.b"))
        self.assertIsNone(_value_at({"a": 1}, "missing"))


class TestTheConnector(unittest.TestCase):
    def setUp(self):
        _Client.instances.clear()
        _install_fake()
        self.addCleanup(_remove_fake)

    def _conn(self, uri="mongodb://host:27017/shop"):
        return MongoConnector(uri, "mongo-shop")

    def test_assets_lists_collections_with_flattened_columns(self):
        c = self._conn()
        assets = {a.name: a for a in c.assets()}
        self.assertIn("orders", assets)
        self.assertEqual(assets["orders"].kind, "collection")
        self.assertEqual(assets["orders"].row_count, 2)
        self.assertIn("customer.nif", assets["orders"].columns)
        self.assertIn("items.sku", assets["orders"].columns)
        self.assertIn("tags", assets["orders"].columns)
        # The sample size is reported, not implied.
        self.assertEqual(assets["orders"].extras["sampled_documents"], 2)

    def test_system_collections_are_skipped(self):
        c = self._conn()
        self.assertNotIn("system.profile", {a.name for a in c.assets()})

    def test_values_reads_one_field_with_a_limit(self):
        c = self._conn()
        self.assertEqual(list(c.values("orders", "total")), [10.0, 4.5])
        self.assertEqual(list(c.values("orders", "total", limit=1)), [10.0])

    def test_values_reads_a_nested_path(self):
        c = self._conn()
        self.assertEqual(list(c.values("orders", "customer.nif")), ["12345678Z", None])

    def test_iter_rows_yields_flattened_paths(self):
        c = self._conn()
        first = next(iter(c.iter_rows("orders")))
        self.assertEqual(first["customer.name"], "Ana")
        self.assertEqual(first["tags"], ["vip", "eu"])

    def test_a_uri_without_a_database_falls_back_to_the_first(self):
        c = self._conn("mongodb://host:27017")
        # "shop" is the only non-administrative database.
        self.assertEqual({a.name for a in c.assets()}, {"orders"})

    def test_close_closes_the_client(self):
        c = self._conn()
        c.close()
        self.assertTrue(_Client.instances[-1].closed)


def _block_fake() -> None:
    """Make ``import pymongo`` fail **whatever is installed**.

    ``sys.modules[name] = None`` is the interpreter's own way of saying "this
    module is not importable": a subsequent ``import`` raises ``ImportError``
    instead of going to the finders. It is the only way to test the missing
    dependency on a machine that *has* the dependency — ``_remove_fake()`` alone
    stopped working the moment ``pymongo`` was installed for the live-engines
    sweep `[M]`, and the alternative (skip when installed) would delete the check
    on exactly the hosts that exercise the connector most.
    """
    sys.modules["pymongo"] = None  # type: ignore[assignment]


class TestMissingDependency(unittest.TestCase):
    def test_a_missing_pymongo_is_a_clear_systemexit(self):
        _block_fake()
        self.addCleanup(_remove_fake)
        with self.assertRaises(SystemExit) as ctx:
            MongoConnector("mongodb://host:27017/shop", "s")
        self.assertIn("pymongo", str(ctx.exception))

    def test_the_block_really_makes_the_import_fail(self):
        """Premise of the test above: on a host with pymongo, the block bites."""
        import importlib

        _block_fake()
        self.addCleanup(_remove_fake)
        with self.assertRaises(ImportError):
            importlib.import_module("pymongo")


if __name__ == "__main__":
    unittest.main()
