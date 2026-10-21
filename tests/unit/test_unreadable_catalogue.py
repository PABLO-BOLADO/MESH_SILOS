"""A catalogue that cannot be read must say so (B1).

The defect this module exists for has no stack trace and no error line. Three
``except Exception: continue`` blocks in ``SQLAlchemyConnector.assets()`` used to
drop work without leaving a mark, so on a real Postgres a table whose
``get_columns`` failed simply **vanished from the map** and the product reported
a clean run `[A]`. An operator reading ``12 tables`` has no way to tell

    "your database has 12 tables"        from
    "your database has 13 and I read 12"

and the second is the expensive one, because the next move is to conclude the
missing table is not there.

There is no server on this machine, so the failures are produced through a fake
inspector rather than a real one. That is honest here for a specific reason: the
code under test is the **error handling**, and the error handling is what a fake
can exercise exactly. What a fake cannot prove — that a real dialect raises — is
not claimed, and the tests that need a server stay ``[MISSING]`` in
``tools/_live_engines_e2e.py``.

The assertion that matters most is not "``unreadable`` is non-empty". It is the
pair: the readable table is still in ``assets()`` **and** the unreadable one is
in ``unreadable``. A fix that reported everything as unreadable would pass the
first half and lose the product.
"""

from __future__ import annotations

import pytest

pytest.importorskip(
    "sqlalchemy",
    reason="the connector is SQLAlchemy-backed; nothing here can be faked further down",
)

from mesh_silos.connectors import sqlalchemy_connector as mod  # noqa: E402
from mesh_silos.connectors.sqlalchemy_connector import SQLAlchemyConnector  # noqa: E402


class _Boom(Exception):
    """A dialect failure with a message, so the reported reason is checkable."""


class FakeInspector:
    """An inspector whose failure is chosen per table, per call.

    ``fail`` maps ``(kind, table)`` to an exception; anything not named succeeds
    and returns a plausible answer, so a test can say *exactly* which read
    breaks while every other read behaves.
    """

    def __init__(
        self,
        *,
        schemas: list[str] | None = None,
        tables: dict[str, list[str]] | None = None,
        views: dict[str, list[str]] | None = None,
        fail: dict[tuple[str, str], Exception] | None = None,
        fail_schema_list: Exception | None = None,
    ) -> None:
        self._schemas = schemas if schemas is not None else ["public"]
        self._tables = tables or {"public": ["customers", "orders"]}
        self._views = views or {}
        self._fail = fail or {}
        self._fail_schema_list = fail_schema_list
        self.calls: list[tuple[str, str]] = []

    def _check(self, kind: str, table: str = "") -> None:
        self.calls.append((kind, table))
        exc = self._fail.get((kind, table))
        if exc is not None:
            raise exc

    def get_schema_names(self) -> list[str]:
        self._check("schema_list")
        if self._fail_schema_list is not None:
            raise self._fail_schema_list
        return list(self._schemas)

    def get_table_names(self, schema: str | None = None) -> list[str]:
        self._check("table_list", schema or "")
        return list(self._tables.get(schema or "", []))

    def get_view_names(self, schema: str | None = None) -> list[str]:
        self._check("view_list", schema or "")
        return list(self._views.get(schema or "", []))

    def get_columns(self, table: str, schema: str | None = None) -> list[dict]:
        self._check("columns", table)
        return [
            {"name": f"{table}_id", "type": object()},
            {"name": "value", "type": object()},
        ]

    def get_pk_constraint(self, table: str, schema: str | None = None) -> dict:
        self._check("primary_key", table)
        return {"constrained_columns": [f"{table}_id"]}

    def get_foreign_keys(self, table: str, schema: str | None = None) -> list[dict]:
        self._check("foreign_keys", table)
        return []


def _connector_with(inspector: FakeInspector, monkeypatch) -> SQLAlchemyConnector:
    """A real connector whose *inspector* is the fake above.

    Built through ``object.__new__`` on purpose: the point of these tests is
    ``assets()``, and opening a real engine would add a dependency the test does
    not need. ``count_rows`` is the only other method ``assets()`` reaches, and
    it opens a connection — so it is replaced too, and the replacement records
    the same way the real one would.
    """
    conn = object.__new__(SQLAlchemyConnector)
    conn._silo = "fake"
    conn._uri = "sqlalchemy+postgresql://fake/db"
    conn._unreadable = []
    conn._enumerated = 0

    monkeypatch.setattr(mod, "inspect", lambda _engine: inspector, raising=True)
    conn._engine = object()  # only handed to the patched ``inspect``
    return conn


@pytest.fixture
def patched_rows(monkeypatch):
    """Replace ``count_rows`` with a no-op that never fails by default."""

    def _install(conn: SQLAlchemyConnector, *, fail_for: set[str] | None = None):
        bad = fail_for or set()

        def count_rows(asset: str, *, schema: str = "", catalog: str = "") -> int:
            if asset in bad:
                conn._note_unreadable(
                    "row_count", _Boom("permission denied"), schema=schema, asset=asset
                )
                return -1
            return 7

        monkeypatch.setattr(conn, "count_rows", count_rows)
        return conn

    return _install


class TestOneTableFailsAndTheOtherSurvives:
    def test_the_readable_table_is_still_returned(self, monkeypatch, patched_rows):
        insp = FakeInspector(fail={("columns", "orders"): _Boom("type not supported")})
        conn = patched_rows(_connector_with(insp, monkeypatch))

        assets = conn.assets()

        assert [a.name for a in assets] == ["customers"], (
            "a table whose reflexion failed must not take the readable ones with it"
        )
        assert assets[0].columns == ("customers_id", "value")

    def test_the_unreadable_table_is_reported_with_its_reason(self, monkeypatch, patched_rows):
        insp = FakeInspector(fail={("columns", "orders"): _Boom("type not supported")})
        conn = patched_rows(_connector_with(insp, monkeypatch))

        conn.assets()
        report = conn.diagnostics()

        assert report["unreadable_count"] == 1
        entry = report["unreadable"][0]
        assert entry["kind"] == "columns"
        assert entry["asset"] == "orders"
        assert entry["schema"] == "public"
        assert entry["reason"].startswith("_Boom: "), (
            "the report must name the exception type, or an operator has to guess "
            "whether it was a grant, a type or a socket"
        )
        assert "type not supported" in entry["reason"]

    def test_no_table_is_lost_between_the_two_lists(self, monkeypatch, patched_rows):
        """The invariant, stated as arithmetic: 2 enumerated = 1 + 1."""
        insp = FakeInspector(fail={("columns", "orders"): _Boom("nope")})
        conn = patched_rows(_connector_with(insp, monkeypatch))

        assets = conn.assets()
        report = conn.diagnostics()

        assert len(assets) + report["unreadable_count"] == 2

    def test_every_asset_carries_the_count_so_a_page_can_say_so(self, monkeypatch, patched_rows):
        insp = FakeInspector(fail={("columns", "orders"): _Boom("nope")})
        conn = patched_rows(_connector_with(insp, monkeypatch))

        assets = conn.assets()

        assert assets[0].extras["unreadable_count"] == 1
        assert "unreadable" not in assets[0].extras, (
            "the full list belongs to the silo, not to each of its 3 000 assets"
        )


class TestTheNamespaceListItself:
    def test_a_failing_schema_list_is_reported_not_assumed_empty(self, monkeypatch, patched_rows):
        insp = FakeInspector(fail_schema_list=_Boom("catalog unreachable"))
        # With the schema list unavailable the connector falls back to the
        # default namespace, which this fake also fails: both facts are reported.
        insp._fail[("table_list", "")] = _Boom("no default namespace")
        conn = patched_rows(_connector_with(insp, monkeypatch))

        assets = conn.assets()
        report = conn.diagnostics()

        assert assets == []
        kinds = {u["kind"] for u in report["unreadable"]}
        assert "schema_list" in kinds
        assert report["unreadable_count"] >= 2

    def test_a_failing_table_list_for_one_namespace_keeps_the_others(self, monkeypatch, patched_rows):
        insp = FakeInspector(
            schemas=["public", "staging"],
            tables={"public": ["customers"], "staging": ["tmp"]},
            fail={("table_list", "staging"): _Boom("permission denied")},
        )
        conn = patched_rows(_connector_with(insp, monkeypatch))

        assets = conn.assets()
        report = conn.diagnostics()

        assert [a.name for a in assets] == ["customers"]
        assert [u["kind"] for u in report["unreadable"]] == ["table_list"]
        assert report["unreadable"][0]["schema"] == "staging"


class TestDeclaredKeysAndCounts:
    def test_a_failing_primary_key_keeps_the_table_and_reports_the_key(
        self, monkeypatch, patched_rows
    ):
        insp = FakeInspector(fail={("primary_key", "orders"): _Boom("no such column")})
        conn = patched_rows(_connector_with(insp, monkeypatch))

        assets = conn.assets()
        report = conn.diagnostics()

        by_name = {a.name: a for a in assets}
        assert set(by_name) == {"customers", "orders"}, (
            "a table whose PK cannot be reflected is still a table"
        )
        assert by_name["orders"].primary_key == ()
        assert [u["kind"] for u in report["unreadable"]] == ["primary_key"]
        assert report["unreadable"][0]["asset"] == "orders"

    def test_a_failing_row_count_is_reported_as_a_count_not_as_a_missing_table(
        self, monkeypatch, patched_rows
    ):
        insp = FakeInspector()
        conn = patched_rows(_connector_with(insp, monkeypatch), fail_for={"orders"})

        assets = conn.assets()
        report = conn.diagnostics()

        by_name = {a.name: a for a in assets}
        assert set(by_name) == {"customers", "orders"}
        assert by_name["orders"].row_count == -1
        assert [u["kind"] for u in report["unreadable"]] == ["row_count"]
        assert by_name["customers"].extras["unreadable_count"] == 1


class TestTheSystemNamespaceRuleDoesNotDeleteUserTables:
    """Excluding the wrong namespace loses tables exactly as surely as an
    exception does, and the old rule did it in both directions at once `[M]`.

    ``_SYSTEM_SCHEMAS`` held bare names and was compared against whatever the
    dialect returned. With a dialect that qualifies schemas by catalog that is
    two failures in one line: ``system.information_schema`` matched nothing (so
    the engine's own catalog was enumerated as if it were the operator's), and
    ``analitica.main`` matched nothing (accidentally right, but by luck). The
    mirror-image rule — compare the last segment only — would have fixed the
    first and **deleted the operator's tables** through the second, because in
    that dialect ``main`` is where the data is.
    """

    @pytest.mark.parametrize(
        "name",
        [
            "information_schema",
            "pg_catalog",
            "pg_toast",
            "sys",
            "system.information_schema",
            "system.main",
            "temp.main",
            "main",
            "temp",
            "",
        ],
    )
    def test_system_namespaces_are_recognised(self, name):
        assert SQLAlchemyConnector._is_system_namespace(name) is True

    @pytest.mark.parametrize(
        "name",
        [
            "analitica.main",
            "public",
            "ventas",
            "staging",
            "analitica.staging",
            "information_schemata",
            "my_main",
        ],
    )
    def test_the_operators_own_namespaces_are_kept(self, name):
        assert SQLAlchemyConnector._is_system_namespace(name) is False

    def test_the_qualified_main_is_the_one_a_naive_rule_would_have_dropped(self):
        """The concrete case, named, so a future simplification fails here.

        ``analitica.main`` is the DuckDB file's own schema: the tables are in
        it. ``system.main`` is the engine's catalog of the same name. The two
        differ only by their first segment, which is why the rule looks at it.
        """
        assert SQLAlchemyConnector._is_system_namespace("analitica.main") is False
        assert SQLAlchemyConnector._is_system_namespace("system.main") is True

    def test_a_qualified_system_schema_is_not_enumerated(self, monkeypatch, patched_rows):
        insp = FakeInspector(
            schemas=["analitica.main", "system.information_schema", "temp.main"],
            tables={"analitica.main": ["contratos"]},
        )
        conn = patched_rows(_connector_with(insp, monkeypatch))

        assets = conn.assets()

        assert [a.name for a in assets] == ["contratos"]
        asked = {schema for kind, schema in insp.calls if kind == "table_list"}
        assert asked == {"analitica.main"}, (
            f"the engine's own catalogs were enumerated: {sorted(asked)}"
        )
        assert assets[0].schema == "analitica.main"


class TestAnEmptyListIsNeverAmbiguous:
    def test_a_genuinely_empty_database_explains_itself_without_failure(
        self, monkeypatch, patched_rows
    ):
        insp = FakeInspector(tables={"public": []})
        conn = patched_rows(_connector_with(insp, monkeypatch))

        assets = conn.assets()
        report = conn.diagnostics()

        assert assets == []
        assert report["unreadable"] == [], "an empty database is not a failure"
        assert report["enumerated"] >= 1, (
            "and it is not silence either: the database was asked and answered"
        )

    def test_nothing_enumerated_always_comes_with_a_reason(self, monkeypatch, patched_rows):
        """The contract: ``assets() == []`` is explained by one of the two things.

        Either ``unreadable`` says what failed, or ``enumerated`` proves the
        catalogue was read. Both zero would be the silent-empty case this whole
        module exists to make impossible.
        """
        insp = FakeInspector(fail_schema_list=_Boom("down"))
        insp._fail[("table_list", "")] = _Boom("down")
        insp._fail[("view_list", "")] = _Boom("down")
        conn = patched_rows(_connector_with(insp, monkeypatch))

        assert conn.assets() == []
        report = conn.diagnostics()
        assert report["enumerated"] == 0
        assert report["unreadable"], (
            "an empty list with nothing enumerated and nothing reported is the "
            "exact defect B1 exists to remove"
        )
