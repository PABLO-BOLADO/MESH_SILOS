"""The SQL dialects, and the error an operator gets when one is not installed.

Two separate packages have to be present for ``sqlalchemy+trino://…`` to open —
the **SQLAlchemy dialect** and the **DBAPI** — and when either is missing the
raw failure names nothing installable:

    NoSuchModuleError: Can't load plugin: sqlalchemy.dialects:trino
    ModuleNotFoundError: No module named 'pyodbc'

Neither says which package to `uv pip install`, which ``mesh-silos[…]`` extra
installs it, or that the connector itself is fine. These tests pin the messages
and, more importantly, pin the *facts* they assert: every extra named must exist
in ``pyproject.toml``, every dialect must be one SQLAlchemy can resolve, and
every dialect is still handed to SQLAlchemy rather than refused — the table only
explains a failure, it never causes one.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from mesh_silos.connectors import open_silo, registered_schemes
from mesh_silos.connectors.sqlalchemy_connector import (
    _DIALECTS,
    _MODULE_DIALECTS,
    _dialect_plugin_installed,
    _missing_driver_hint,
    _missing_dialect_hint,
    dialect_support,
    driver_is_available,
    unavailable_dialects,
)

REPO = Path(__file__).resolve().parents[2]


def _declared_extras() -> dict[str, list[str]]:
    with (REPO / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)["project"]["optional-dependencies"]


class TestTheTableIsWellFormed:
    def test_every_dialect_is_one_sqlalchemy_can_resolve(self):
        """The names are SQLAlchemy's, not ours to invent.

        A dialect declared as **core** (no plugin distribution) must load with
        nothing installed — if it does not, the table is claiming a plugin it
        does not admit to, and the message would tell the operator to install a
        driver when the dialect is the missing piece. A dialect declared as a
        **plugin** may fail here: that is precisely why the package is recorded.
        """
        from sqlalchemy.dialects import registry

        for dialect, spec in _DIALECTS.items():
            if spec["dialect_package"]:
                continue
            try:
                registry.load(dialect)
            except Exception as exc:  # noqa: BLE001
                pytest.fail(
                    f"{dialect!r} is declared as a core dialect (no plugin "
                    f"package) but SQLAlchemy cannot load it: {exc}"
                )

    def test_the_extra_every_message_names_actually_exists(self):
        """A message may not tell an operator to install something unpublished."""
        extras = _declared_extras()
        for dialect, spec in _DIALECTS.items():
            if not spec["extra"]:
                continue
            assert spec["extra"] in extras, (
                f"{dialect!r} tells the operator to install "
                f"'mesh-silos[{spec['extra']}]', which pyproject.toml does not declare"
            )

    def test_every_plugin_dialect_is_installed_by_its_own_extra(self):
        """The plugin package named must be one the named extra delivers.

        Otherwise the message is internally inconsistent: it says "install the
        dialect" and "install the extra" as though both would do it.
        """
        extras = _declared_extras()
        for dialect, spec in _DIALECTS.items():
            plugin = spec["dialect_package"]
            if not plugin:
                continue
            declared = " ".join(extras.get(spec["extra"], [])).lower()
            assert plugin.lower() in declared, (
                f"{dialect!r} names {plugin!r} as its dialect distribution, but "
                f"the [{spec['extra']}] extra does not install it: {extras.get(spec['extra'])}"
            )

    def test_every_driver_association_points_at_a_real_dialect(self):
        for module, dialect in _MODULE_DIALECTS.items():
            assert dialect in _DIALECTS
            assert module in _DIALECTS[dialect]["drivers"]

    def test_driver_name_lookup_has_no_duplicates(self):
        """One module name may not imply two dialects, or the hint would guess."""
        seen: dict[str, str] = {}
        for dialect, spec in _DIALECTS.items():
            for module in spec["drivers"]:
                assert module not in seen, (
                    f"{module!r} is listed for both {seen.get(module)!r} and {dialect!r}"
                )
                seen[module] = dialect

    def test_sqlite_is_core_and_has_no_extra(self):
        """The one row that must always be usable: it needs nothing installed."""
        assert _DIALECTS["sqlite"]["dialect_package"] == ""
        assert _DIALECTS["sqlite"]["extra"] == ""
        assert dialect_support()["sqlite"]["available"] is True


class TestTheReport:
    def test_shape_and_self_consistency(self):
        report = dialect_support()
        assert set(report) == set(_DIALECTS)
        for dialect, info in report.items():
            assert set(info["installed"]) | set(info["missing"]) == set(info["drivers"])
            assert not set(info["installed"]) & set(info["missing"])
            assert info["available"] is (info["dialect"] != "missing" and bool(info["installed"]))
            if info["dialect"] == "core":
                assert info["plugin_package"] == ""

    def test_availability_matches_a_direct_probe(self):
        """The report may not claim something a direct check contradicts."""
        for dialect, info in dialect_support().items():
            plugin = _dialect_plugin_installed(dialect)
            assert (info["dialect"] != "missing") is plugin, dialect
            for module in info["installed"]:
                assert driver_is_available(module)

    def test_unavailable_dialects_explains_each_one_and_names_only_the_broken_part(self):
        reasons = unavailable_dialects()
        for dialect, reason in reasons.items():
            assert dialect in _DIALECTS
            info = _DIALECTS[dialect]
            if info["dialect_package"] and not _dialect_plugin_installed(dialect):
                assert info["dialect_package"] in reason
            else:
                assert info["drivers"][0] in reason
        assert "sqlite" not in reasons, "sqlite needs nothing installed"

    def test_a_missing_driver_never_hides_a_dialect_that_is_actually_keyed(self):
        """The report is the table, and DuckDB left the table on purpose.

        ``duckdb`` was here through ``duckdb-engine``. It is now a native
        connector with its own scheme, so keeping it in this report would mean
        ``/healthz/deep`` telling an operator that DuckDB is unavailable while
        ``duckdb:x.duckdb`` works. The set is pinned exactly so that adding or
        removing a dialect is a decision someone has to write down.
        """
        report = dialect_support()
        assert set(report) == {"postgresql", "mysql", "mssql", "oracle", "sqlite", "trino"}
        assert "duckdb" not in report, (
            "duckdb is a native connector now: reporting it as a SQLAlchemy "
            "dialect would contradict the scheme that actually works"
        )


class TestDriverIsAvailableDoesNotImport:
    def test_it_reports_absence_without_raising(self):
        assert driver_is_available("definitely_not_a_real_module_xyz") is False

    def test_it_finds_the_stdlib(self):
        assert driver_is_available("sqlite3") is True

    def test_a_dotted_name_with_an_absent_parent_is_false_not_an_error(self):
        # ``find_spec`` raises ImportError for ``a.b`` when ``a`` is missing, so
        # the helper has to swallow exactly that.
        assert driver_is_available("no_such_parent_xyz.no_such_child") is False


class TestTheDriverHint:
    def test_it_names_the_package_the_dialect_and_the_extra(self):
        exc = ModuleNotFoundError("No module named 'pyodbc'")
        exc.name = "pyodbc"
        hint = _missing_driver_hint(exc)
        assert hint is not None
        assert "pyodbc" in hint
        assert "mssql" in hint
        assert "mesh-silos[mssql]" in hint
        assert "uv pip install" in hint

    def test_it_does_not_repeat_the_driver_clause_it_is_explaining(self):
        """It stated the driver requirement twice in the first draft."""
        exc = ModuleNotFoundError("No module named 'pyodbc'")
        exc.name = "pyodbc"
        hint = _missing_driver_hint(exc) or ""
        assert hint.count("needs a database driver") == 1

    def test_a_parent_module_name_still_resolves(self):
        # SQLAlchemy imports ``google.cloud.bigquery`` but the interpreter can
        # report ``google`` as the module that was missing.
        exc = ModuleNotFoundError("No module named 'pg8000'")
        exc.name = "pg8000"
        assert "postgresql" in (_missing_driver_hint(exc) or "")

    def test_an_unrelated_missing_module_is_not_claimed(self):
        """Narrow on purpose: a real error must not be rewritten into a wrong one."""
        exc = ModuleNotFoundError("No module named 'numpy'")
        exc.name = "numpy"
        assert _missing_driver_hint(exc) is None

    def test_a_bare_import_error_is_not_claimed(self):
        assert _missing_driver_hint(ImportError("something went wrong")) is None

    def test_it_mentions_the_protocol_siblings(self):
        exc = ModuleNotFoundError("No module named 'psycopg'")
        exc.name = "psycopg"
        hint = _missing_driver_hint(exc) or ""
        assert "redshift" in hint, "the Redshift/Postgres fact is the useful one here"


class TestTheDialectHint:
    def _exc(self, dialect: str) -> Exception:
        return Exception(f"Can't load plugin: sqlalchemy.dialects:{dialect}")

    def test_it_names_the_plugin_distribution(self):
        hint = _missing_dialect_hint(self._exc("trino"))
        assert hint is not None
        assert "sqlalchemy-trino" in hint
        assert "mesh-silos[trino]" in hint

    def test_it_parses_the_dialect_out_of_sqlalchemys_own_message(self):
        """The parser reads the dialect name out of ``NoSuchModuleError``.

        This used ``duckdb`` and asserted the hint named ``duckdb-engine``. That
        was true and is no longer: ``duckdb`` left this table in v0.8.68 when a
        native connector took the scheme, and the hint now does the *more* useful
        thing of sending the caller to it — see the test below. ``trino`` keeps
        this test honest as a dialect that really is a plugin here.
        """
        hint = _missing_dialect_hint(self._exc("trino"))
        assert hint is not None
        assert "trino" in hint

    def test_duckdb_gets_sent_to_the_native_connector_not_a_plugin(self):
        """DuckDB's own regression, stated as advice rather than as a version pin.

        ``duckdb-engine`` is what broke: it emulates PostgreSQL, referenced a
        ``pg_catalog`` table DuckDB no longer has, and returned zero tables with
        no error `[M]``. The hint must not send anyone back down that road — it
        must name the URI form that reaches the native connector, and that form
        must actually be registered.
        """
        assert "sqlalchemy+duckdb" in registered_schemes(), (
            "the hint would point at a scheme that does not resolve"
        )
        hint = _missing_dialect_hint(self._exc("duckdb"))
        assert hint is not None
        assert "duckdb://" in hint
        assert "duckdb-engine" not in hint, (
            "naming the broken emulation as the fix is the defect wearing a hint"
        )

    def test_it_redirects_to_the_dedicated_connector_when_one_exists(self):
        """The most useful thing to say about ``sqlalchemy+snowflake://``.

        It fails here while ``snowflake://`` — the connector ``cloud.py``
        registers — works, and no SQLAlchemy plugin is involved. Asserted
        against the live registry so the advice cannot point at a scheme that
        was renamed away.
        """
        hint = _missing_dialect_hint(self._exc("snowflake"))
        assert hint is not None
        assert "snowflake" in registered_schemes()
        assert "`snowflake://" in hint

    def test_a_message_that_is_not_about_a_plugin_is_not_claimed(self):
        assert _missing_dialect_hint(ValueError("unrelated")) is None

    def test_a_dialect_with_no_connector_and_no_table_entry_is_not_claimed(self):
        assert _missing_dialect_hint(self._exc("nonesuch")) is None


class TestEndToEndThroughTheRegistry:
    def test_sqlite_still_opens(self, tmp_path):
        """The regression that matters most: adding hints must not break the
        one dialect that needs nothing installed."""
        db = tmp_path / "silo.db"
        import sqlite3

        with sqlite3.connect(db) as conn:
            conn.execute("CREATE TABLE t (a TEXT)")
        conn = open_silo(f"sqlalchemy+sqlite:///{db}")
        try:
            names = [a.name for a in conn.assets()]
        finally:
            conn.close()
        assert "t" in names

    def test_a_missing_dialect_plugin_raises_with_an_actionable_message(self):
        if _dialect_plugin_installed("trino"):
            pytest.skip("trino's dialect is installed here, so the failure cannot occur")
        with pytest.raises(Exception) as info:
            open_silo("sqlalchemy+trino://host:8080/catalog")
        message = str(info.value)
        assert "sqlalchemy-trino" in message
        assert "uv pip install" in message
        assert "mesh-silos[trino]" in message

    def test_a_missing_driver_raises_with_an_actionable_message(self):
        if driver_is_available("pyodbc") or driver_is_available("pymssql"):
            pytest.skip("an mssql driver is installed here")
        with pytest.raises(Exception) as info:
            open_silo("sqlalchemy+mssql+pyodbc://host/db")
        message = str(info.value)
        assert "pyodbc" in message
        assert "uv pip install pyodbc" in message

    def test_an_unreachable_host_is_not_mistaken_for_a_missing_install(self):
        """The narrowness that keeps the messages honest.

        A Postgres DSN with a bogus host has its driver installed, so it must
        produce a *connection* error — not one of the install hints. If the
        translation ever widened to "any failure", this is what would catch it.
        """
        if not driver_is_available("psycopg"):
            pytest.skip("no psycopg installed, so this cannot be distinguished")
        with pytest.raises(Exception) as info:
            conn = open_silo(
                "sqlalchemy+postgresql+psycopg://nosuchhost.invalid:5432/db"
                "?connect_timeout=1&sslmode=disable"
            )
            conn.assets()
        message = str(info.value)
        assert "uv pip install" not in message, message
