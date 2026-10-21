"""The native DuckDB connector, against real files (B2).

DuckDB ships a wheel, so these are **not** mocks: every test below writes a real
``.duckdb`` file with real schemas, keys and rows, and reads it back through
``open_silo``. What a mock would hide is exactly what broke the previous path.

Why this connector exists at all, in one sentence: the ``sqlalchemy+duckdb`` route
went through ``duckdb-engine``, which emulates PostgreSQL, and its column query
references ``pg_catalog.pg_collation`` — a table DuckDB no longer exposes. The
driver raised, ``assets()`` swallowed it per table, and a silo registered **zero
tables with no error** `[M]`. The defect was the emulation, not the database.

The tests are grouped by the claim each one makes. The two that matter most are
not "it returns tables" (any broken connector can return one table) but:

* **two schemas with the same table name stay two tables** — the identity fix;
* **the system schemas are excluded, and the premise that they exist is asserted**
  — because "the filter works" is untestable if the thing being filtered never
  appears.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pytest

duckdb = pytest.importorskip(
    "duckdb",
    reason='DuckDB is an optional extra: `uv pip install "mesh-silos[duckdb]"`',
)

from mesh_silos.connectors import open_silo, registered_schemes  # noqa: E402
from mesh_silos.connectors.duckdb_connector import DuckDBConnector  # noqa: E402
from mesh_silos.connectors.sqlalchemy_connector import SQLAlchemyConnector  # noqa: E402

#: Named ``warehouse`` and not ``analitica`` on purpose `[M]`: a DuckDB file's
#: **catalog** takes the file's stem, so ``analitica.duckdb`` plus a schema named
#: ``analitica`` makes every ``analitica.…`` reference ambiguous
#: (``Binder Error: Ambiguous reference to catalog or schema``). The fixture has
#: to keep the two names apart, and so does anyone writing such a file.


def _nifs(n: int = 24) -> list[str]:
    """Synthetic Spanish NIFs, the shape the identifier worker recognises.

    Fictional, and the same generator the ``real_engines`` fixture uses so the
    two cannot drift: 8 digits plus the control letter. ``X1``/``X2`` — the first
    thing I tried — produce no pair at all, because a two-value column of
    arbitrary strings is neither an identifier nor a distribution worth
    comparing `[M]`.
    """
    letters = "TRWAGMYFPDXBNJZSQVHLCKE"
    return [f"{10_000_000 + i * 7_919:08d}{letters[i % 23]}" for i in range(n)]


def _build(path: Path) -> None:
    """Two schemas, a view, a primary key, a foreign key, and rows."""
    con = duckdb.connect(str(path))
    try:
        con.execute("CREATE SCHEMA analitica")
        con.execute("CREATE SCHEMA staging")
        con.execute(
            "CREATE TABLE analitica.clientes "
            "(dni VARCHAR PRIMARY KEY, nombre VARCHAR, alta DATE)"
        )
        con.execute(
            "CREATE TABLE analitica.polizas ("
            "  id INTEGER PRIMARY KEY,"
            "  dni VARCHAR REFERENCES analitica.clientes(dni),"
            "  prima DOUBLE"
            ")"
        )
        # The same table name in another schema: the identity case.
        con.execute("CREATE TABLE staging.clientes (dni VARCHAR, otro HUGEINT)")
        con.execute("CREATE VIEW analitica.vista AS SELECT dni FROM analitica.clientes")
        con.executemany(
            "INSERT INTO analitica.clientes VALUES (?,?,?)",
            [(nif, f"Cliente {i}", "2020-01-01") for i, nif in enumerate(_nifs())],
        )
    finally:
        con.close()


class _DuckCase(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.db = Path(self._td.name) / "warehouse.duckdb"
        _build(self.db)

    def open(self, uri: str | None = None) -> DuckDBConnector:
        c = open_silo(uri or f"duckdb:{self.db.as_posix()}", "warehouse")
        self.addCleanup(c.close)
        assert isinstance(c, DuckDBConnector)
        return c


class TestRouting(unittest.TestCase):
    def test_both_documented_uri_forms_reach_this_connector(self):
        """``duckdb:`` and ``sqlalchemy+duckdb://`` must not diverge.

        The second form is the one the docs already told operators to use, and
        the one that was broken. Registering the scheme explicitly is what makes
        it mean the native path instead of SQLAlchemy's emulation — the registry
        matches an exact scheme before its ``sqlalchemy+`` prefix fallback.
        """
        for scheme in ("duckdb", "sqlalchemy+duckdb"):
            with self.subTest(scheme=scheme):
                self.assertIn(scheme, set(registered_schemes()))

    def test_the_sqlalchemy_prefix_does_not_win(self):
        """A regression guard with teeth: the *class* is what was wrong before."""
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "w.duckdb"
            _build(db)
            c = open_silo(f"sqlalchemy+duckdb:///{db.as_posix()}", "w")
            try:
                self.assertIsInstance(c, DuckDBConnector)
                self.assertNotIsInstance(c, SQLAlchemyConnector)
            finally:
                c.close()

    def test_both_schemes_produce_the_same_class_and_it_is_native(self):
        """The URIs are two spellings of one path; the class proves it.

        ``duckdb:`` and ``sqlalchemy+duckdb:///`` must not diverge, because the
        second one is the form the documentation and
        ``tools/_live_engines_e2e.py`` both send. A comment in that tool said
        there was no native connector until BACK-B2 — and a comment is not a
        guard, so this asserts the behaviour it describes. ``type(...) is``
        rather than ``isinstance``: a subclass that re-derived its catalogue
        through SQLAlchemy would still pass an ``isinstance`` check.
        """
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "w.duckdb"
            _build(db)
            uris = {
                "duckdb": f"duckdb:{db.as_posix()}",
                "sqlalchemy+duckdb": f"sqlalchemy+duckdb:///{db.as_posix()}",
            }
            classes = {}
            for label, uri in uris.items():
                with self.subTest(scheme=label):
                    c = open_silo(uri, "w")
                    try:
                        self.assertIs(type(c), DuckDBConnector, label)
                        self.assertNotIsInstance(c, SQLAlchemyConnector, label)
                        self.assertTrue(c.assets(), f"{label} read no catalogue")
                        classes[label] = type(c)
                    finally:
                        c.close()
            self.assertEqual(
                len(set(classes.values())), 1,
                f"the two URI forms reach different connectors: {classes}",
            )

    def test_a_bare_path_is_inferred_from_the_extension(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "w.duckdb"
            _build(db)
            c = open_silo(str(db), "w")
            try:
                self.assertIsInstance(c, DuckDBConnector)
                self.assertTrue(c.assets())
            finally:
                c.close()

    def test_a_windows_drive_letter_survives_the_three_slash_form(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "w.duckdb"
            _build(db)
            c = open_silo(f"duckdb:///{db.as_posix()}", "w")
            try:
                self.assertTrue(c.assets(), "the path parsed to somewhere else")
            finally:
                c.close()


class TestWhatItReads(_DuckCase):
    def test_tables_views_columns_and_types(self):
        assets = {a.qualified_name: a for a in self.open().assets()}
        assert set(assets) == {
            "analitica.clientes",
            "analitica.polizas",
            "analitica.vista",
            "staging.clientes",
        }
        assert assets["analitica.clientes"].columns == ("dni", "nombre", "alta")
        assert assets["analitica.clientes"].extras["column_types"] == {
            "dni": "VARCHAR",
            "nombre": "VARCHAR",
            "alta": "DATE",
        }
        assert assets["analitica.vista"].kind == "view"
        assert assets["analitica.clientes"].kind == "table"

    def test_primary_keys(self):
        assets = {a.qualified_name: a for a in self.open().assets()}
        assert assets["analitica.clientes"].primary_key == ("dni",)
        assert assets["analitica.polizas"].primary_key == ("id",)
        assert assets["staging.clientes"].primary_key == ()

    def test_foreign_keys_point_at_the_parent_table_and_column(self):
        assets = {a.qualified_name: a for a in self.open().assets()}
        assert assets["analitica.polizas"].foreign_keys == (
            (("dni",), "analitica", "clientes", ("dni",)),
        )

    def test_row_counts_are_exact_here_and_not_estimates(self):
        """24 rows really were inserted, and the count is 24, not the estimate."""
        assets = {a.qualified_name: a for a in self.open().assets()}
        assert assets["analitica.clientes"].row_count == len(_nifs())
        assert assets["staging.clientes"].row_count == 0, (
            "an empty table is 0, not -1: -1 means 'not reported', and this one was"
        )

    def test_a_good_catalogue_reports_nothing_unreadable(self):
        c = self.open()
        c.assets()
        assert c.diagnostics() == {"unreadable": [], "unreadable_count": 0, "enumerated": 4}


class TestSchemasAreIdentity(_DuckCase):
    def test_the_same_table_name_in_two_schemas_stays_two_tables(self):
        assets = [a for a in self.open().assets() if a.name == "clientes"]
        assert len(assets) == 2
        assert {a.schema for a in assets} == {"analitica", "staging"}
        assert {a.qualified_name for a in assets} == {
            "analitica.clientes",
            "staging.clientes",
        }, "the schema has to be in the identity or one table overwrites the other"

    def test_the_default_schema_is_reported_as_no_namespace(self):
        """A DuckDB file whose tables are all in ``main`` reads like a CSV silo.

        The same choice the SQLAlchemy connector makes for SQLite, and for the
        same reason: an id of ``duckdb_file.main.contratos`` is noise, and a
        *named* schema always renders with its name, so dropping ``main`` cannot
        cause a collision.
        """
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "flat.duckdb"
            con = duckdb.connect(str(db))
            try:
                con.execute("CREATE TABLE contratos (dni VARCHAR)")
            finally:
                con.close()
            c = open_silo(f"duckdb:{db.as_posix()}", "flat")
            try:
                assets = c.assets()
                assert [a.name for a in assets] == ["contratos"]
                assert assets[0].schema == ""
                assert assets[0].qualified_name == "contratos"
            finally:
                c.close()


class TestSystemSchemasAreExcluded(_DuckCase):
    def test_the_premise_duckdb_really_does_expose_system_schemas(self):
        """Without this, "the filter works" tests nothing.

        Measured on ``duckdb 1.5.6`` `[M]`: ``information_schema.schemata``
        returns ``system.information_schema``, ``system.main``,
        ``system.pg_catalog``, ``temp.main`` and the file's own catalog. The
        exclusion has something to exclude.
        """
        con = duckdb.connect(str(self.db), read_only=True)
        try:
            pairs = {
                (c, s)
                for c, s in con.execute(
                    "SELECT catalog_name, schema_name FROM information_schema.schemata"
                ).fetchall()
            }
        finally:
            con.close()
        assert ("system", "information_schema") in pairs
        assert ("system", "pg_catalog") in pairs
        assert ("temp", "main") in pairs
        # And the user's own catalog is *not* one of them.
        assert any(cat not in ("system", "temp") for cat, _s in pairs)

    def test_none_of_the_assets_come_from_a_system_namespace(self):
        for asset in self.open().assets():
            assert not DuckDBConnector.is_system_namespace("warehouse", asset.schema or "main"), (
                f"{asset.qualified_name} came from a namespace the engine owns"
            )

    def test_the_rule_separates_the_two_meanings_of_main(self):
        """The distinction the SQLAlchemy path could not make.

        ``system.main`` is the engine's bookkeeping; ``analitica.main`` is a
        file's own data. Same last segment, different first one, opposite
        answers — which is why this connector compares the two columns the
        catalogue gives it instead of parsing a dotted string.
        """
        assert DuckDBConnector.is_system_namespace("system", "main") is True
        assert DuckDBConnector.is_system_namespace("temp", "main") is True
        assert DuckDBConnector.is_system_namespace("system", "information_schema") is True
        assert DuckDBConnector.is_system_namespace("warehouse", "main") is False
        assert DuckDBConnector.is_system_namespace("warehouse", "analitica") is False

    def test_no_information_schema_table_ever_appears(self):
        names = {a.qualified_name for a in self.open().assets()}
        assert not [n for n in names if "information_schema" in n or "pg_catalog" in n]


class TestReading(_DuckCase):
    def test_iter_rows_returns_every_row_as_a_dict(self):
        c = self.open()
        rows = list(c.iter_rows("clientes", schema="analitica"))
        assert [r["dni"] for r in rows] == _nifs()
        assert all(set(r) == {"dni", "nombre", "alta"} for r in rows)

    def test_iter_rows_pages(self):
        c = self.open()
        rows = list(c.iter_rows("clientes", schema="analitica", chunk_size=7))
        assert len(rows) == len(_nifs()), "paging dropped or duplicated rows"
        assert [r["dni"] for r in rows] == _nifs()

    def test_values_yields_one_column_in_order(self):
        c = self.open()
        assert list(c.values("clientes", "dni", schema="analitica")) == _nifs()

    def test_the_limit_is_pushed_into_the_query(self):
        c = self.open()
        assert list(c.values("clientes", "dni", schema="analitica", limit=2)) == _nifs()[:2]

    def test_a_hostile_identifier_is_quoted_rather_than_trusted(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "h.duckdb"
            con = duckdb.connect(str(db))
            try:
                con.execute('CREATE TABLE "evil"" ; DROP TABLE x; --" (a INTEGER)')
                con.execute('INSERT INTO "evil"" ; DROP TABLE x; --" VALUES (1)')
            finally:
                con.close()
            c = open_silo(f"duckdb:{db.as_posix()}", "h")
            try:
                assets = c.assets()
                assert len(assets) == 1, "the table was skipped instead of read"
                assert list(c.values(assets[0].name, "a")) == [1]
            finally:
                c.close()


class TestReadOnly(_DuckCase):
    def test_a_write_is_refused_by_the_engine(self):
        c = self.open()
        with self.assertRaises(Exception) as ctx:
            c._conn.execute("CREATE TABLE should_not_exist (a INTEGER)")
        assert "read-only" in str(ctx.exception).lower() or "read only" in str(ctx.exception).lower()

    def test_the_connector_exposes_no_write_api(self):
        public = {n for n in dir(DuckDBConnector) if not n.startswith("_")}
        assert not public & {"insert", "update", "delete", "execute", "write", "append"}


class TestItSatisfiesTheConnectorProtocol(_DuckCase):
    """The unit tests below never run a weave, so they never saw the missing
    member. This one does, because the failure it pins was found by running the
    sweep and not by running this file `[M]`:

        MESH_E103 Worker crashed: 'DuckDBConnector' object has no attribute
        'silo_name'

    ``matching/orchestrator.py`` reads ``connector.silo_name`` to build each
    silo's manifest, and a connector without it registers its silo, enumerates
    its tables, and then kills the weave. Every member the traversal touches is
    asserted here so the next omission fails in a unit test instead.
    """

    def test_the_members_the_orchestrator_reads_are_present(self):
        c = self.open()
        assert c.silo_name == "warehouse"
        assert callable(c.assets)
        assert callable(c.iter_rows)
        assert callable(c.values)
        assert callable(c.close)

    def test_a_weave_over_a_duckdb_silo_completes(self):
        """The end-to-end proof, small enough to be a unit test.

        Two tables of one silo that share a ``dni`` column, with values shaped
        like real NIFs so the identifier worker has something to recognise. The
        assertion is that a pair actually came out: a weave that runs and
        produces nothing would pass a weaker check while proving nothing, and an
        empty pair list has two causes (no protocol, no values) that must not be
        confused.
        """
        from mesh_silos.matching import OrchestratorConfig, weave

        con = duckdb.connect(str(self.db))
        try:
            con.execute("CREATE TABLE analitica.facturas (dni VARCHAR, importe DOUBLE)")
            con.executemany(
                "INSERT INTO analitica.facturas VALUES (?,?)",
                [(nif, 10.0 + i) for i, nif in enumerate(_nifs())],
            )
        finally:
            con.close()

        c = self.open()
        try:
            graph = weave([c], config=OrchestratorConfig(threads=1))
        finally:
            c.close()
        refs = {ref.asset for pair in graph.all_pairs() for ref in (pair.left, pair.right)}
        assert "clientes" in refs and "facturas" in refs, (
            f"the weave did not pair the two tables: {sorted(refs)}"
        )


class TestRefusals(unittest.TestCase):
    def test_an_in_memory_database_is_refused(self):
        from mesh_silos.connectors.base import ConnectorSourceError

        with self.assertRaises(ConnectorSourceError):
            DuckDBConnector("duckdb::memory:", "mem")

    def test_a_missing_file_is_a_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            DuckDBConnector("duckdb:/does/not/exist.duckdb", "gone")
