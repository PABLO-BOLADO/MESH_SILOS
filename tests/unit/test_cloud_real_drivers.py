"""The warehouse connectors' own code, checked against the REAL drivers.

Everything in ``test_cloud_connectors.py`` runs against recording fakes.
A fake cannot catch a kwarg the driver does not have, a DSN the driver
rejects, a path the driver never reads, or a call that quietly needs an
undeclared dependency — because the fake accepts whatever it was handed.
These tests hand the same code the genuine libraries.

**What was executed, and what was not.** The libraries below were
installed into a scratch environment and imported for real. What is
asserted here is everything that can be reached *without* a server:
imports, ``connect()`` keyword names, DSN parsing, and the construction
of objects that need no socket. **No warehouse was contacted.** Not
Snowflake, not BigQuery, not Databricks, not Postgres, and no
authentication succeeded anywhere; ``snowflake.connector.connect()`` was
reached only as far as the driver's own "Password is empty" check.

Every test skips (``pytest.importorskip``) when its driver is absent, so
the suite stays green on a machine that has none of them.
"""

from __future__ import annotations

import inspect
import pathlib
import sys
import urllib.parse

import pytest

from mesh_silos.connectors.cloud import (
    BigQueryConnector,
    DatabricksConnector,
    SnowflakeConnector,
    _databricks_connect_kwargs,
    _snowflake_connect_kwargs,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# Snowflake: DSN -> the real connect() keywords.
# ---------------------------------------------------------------------------


class TestSnowflakeKwargsAgainstTheRealDriver:
    """``snowflake.connector.connect`` is ``(**kwargs)``, so a wrong kwarg
    is invisible until the server rejects it as an unknown session
    parameter. The names it really knows are in ``DEFAULT_CONFIGURATION``,
    which is readable without a connection."""

    def test_every_kwarg_this_connector_passes_is_a_real_connection_option(self):
        pytest.importorskip("snowflake.connector")
        from snowflake.connector.connection import DEFAULT_CONFIGURATION

        kwargs = _snowflake_connect_kwargs(
            urllib.parse.urlparse(
                "snowflake://user@account/db/schema"
                "?warehouse=WH&role=R&private_key_path=/keys/p8.key"
            )
        )
        assert set(kwargs) <= set(DEFAULT_CONFIGURATION), (
            set(kwargs) - set(DEFAULT_CONFIGURATION)
        )

    def test_a_dsn_naming_only_a_database_no_longer_raises(self):
        """Regression: ``split("/")[1]`` on ``snowflake://u@acct/db``.

        This is the ordinary DSN — a database and no schema — and it
        raised ``IndexError`` inside ``_open`` before ``connect()`` was
        ever called. The fake-driven tests could not see it: they
        override ``_open`` entirely, so the path was never parsed.
        """
        kwargs = _snowflake_connect_kwargs(
            urllib.parse.urlparse("snowflake://user@account/db")
        )
        assert kwargs["database"] == "db"
        assert kwargs["schema"] is None

    def test_two_segments_still_split_into_database_and_schema(self):
        kwargs = _snowflake_connect_kwargs(
            urllib.parse.urlparse("snowflake://user@account/db/schema")
        )
        assert (kwargs["database"], kwargs["schema"]) == ("db", "schema")

    def test_a_bare_account_yields_neither(self):
        kwargs = _snowflake_connect_kwargs(urllib.parse.urlparse("snowflake://account"))
        assert kwargs["database"] is None
        assert kwargs["schema"] is None
        assert kwargs["account"] == "account"

    def test_query_parameters_and_the_key_pair_shortcut(self):
        kwargs = _snowflake_connect_kwargs(
            urllib.parse.urlparse(
                "snowflake://user:pw@account/db?warehouse=WH&role=R"
                "&private_key_path=/keys/p8.key"
            )
        )
        assert kwargs["warehouse"] == "WH"
        assert kwargs["role"] == "R"
        assert kwargs["private_key_file"] == "/keys/p8.key"
        assert kwargs["password"] is None, (
            "a key-pair DSN must not also send the password"
        )

    def test_the_parser_is_the_only_thing_between_the_dsn_and_the_driver(self):
        """The kwargs ``_open`` sends are exactly what this parser built —
        asserted on the class, so a future edit to ``_open`` that bypasses
        the parser cannot pass unnoticed."""
        source = inspect.getsource(SnowflakeConnector._open)
        assert "_snowflake_connect_kwargs(self._parsed)" in source


# ---------------------------------------------------------------------------
# Databricks: the PAT has to reach ``access_token``.
# ---------------------------------------------------------------------------


class TestDatabricksKwargsAgainstTheRealDriver:
    def test_every_kwarg_this_connector_passes_is_a_real_connect_parameter(self):
        dbsql = pytest.importorskip("databricks.sql")
        params = set(inspect.signature(dbsql.connect).parameters)
        kwargs = _databricks_connect_kwargs(
            urllib.parse.urlparse(
                "databricks://dapi123@ws.cloud.databricks.com/sql/1.0/warehouses/abc"
            )
        )
        assert set(kwargs) <= params, set(kwargs) - params

    def test_the_documented_dsn_actually_carries_the_token(self):
        """Regression: only ``parsed.password`` was read.

        ``databricks://<token>@host`` — the form this module's own
        docstring documents — has the token in the *username*, so the
        real driver was handed ``access_token=None`` and authenticated
        from whatever the operator's machine happened to carry instead.
        """
        kwargs = _databricks_connect_kwargs(
            urllib.parse.urlparse(
                "databricks://dapi123@ws.cloud.databricks.com"
                "/sql/1.0/warehouses/abc123"
            )
        )
        assert kwargs["access_token"] == "dapi123"
        assert kwargs["server_hostname"] == "https://ws.cloud.databricks.com"
        assert kwargs["http_path"] == "/sql/1.0/warehouses/abc123"

    def test_the_colon_form_is_still_accepted(self):
        kwargs = _databricks_connect_kwargs(
            urllib.parse.urlparse("databricks://token:dapi123@ws.cloud.databricks.com/x")
        )
        assert kwargs["access_token"] == "dapi123"

    def test_the_metadata_api_calls_use_real_signatures(self):
        dbsql = pytest.importorskip("databricks.sql")
        from databricks.sql.client import Cursor

        assert "schema_name" in inspect.signature(Cursor.tables).parameters
        assert "table_name" in inspect.signature(Cursor.columns).parameters


# ---------------------------------------------------------------------------
# BigQuery: the real Client, and the undeclared pandas/db-dtypes.
# ---------------------------------------------------------------------------


class TestBigQueryAgainstTheRealClient:
    def test_the_kwarg_pair_is_accepted_by_the_real_constructor(self):
        """``bigquery.Client(project=..., credentials=...)`` built for
        real, with credentials that do not authenticate. No request is
        made: ``AnonymousCredentials`` has no network path, so this
        proves the two keyword names without touching a warehouse."""
        bigquery = pytest.importorskip("google.cloud.bigquery")
        from google.auth.credentials import AnonymousCredentials

        client = bigquery.Client(
            project="my-project", credentials=AnonymousCredentials()
        )
        assert client.project == "my-project"
        assert "dataset" in inspect.signature(bigquery.Client.list_tables).parameters
        assert "table" in inspect.signature(bigquery.Client.get_table).parameters
        assert "query" in inspect.signature(bigquery.Client.query).parameters

    def test_count_does_not_go_through_pandas(self):
        """The count is one row of one column.

        ``_count_of`` read it as ``result().to_dataframe().iloc[0,0]``.
        On the real client that calls
        ``_pandas_helpers.verify_pandas_imports``, which raises
        ``ValueError`` when pandas or db-dtypes is missing — and silos
        declares neither, in ``dependencies`` or in the ``all`` extra.
        """
        declared = REPO_ROOT.joinpath("pyproject.toml").read_text(encoding="utf-8")
        assert "pandas" not in declared
        assert "db-dtypes" not in declared and "db_dtypes" not in declared

        bigquery = pytest.importorskip("google.cloud.bigquery")
        row = bigquery.table.Row((7,), {"f0_": 0})
        assert int(row[0]) == 7, "the replacement reads the first column by index"

        # Checked on the compiled code object rather than the source
        # text: the comment in this method names the old call, so a text
        # assertion has to be worded around its own explanation. An
        # attribute lookup appears in ``co_names``; a mention in a
        # comment does not.
        assert "to_dataframe" not in BigQueryConnector._count_of.__code__.co_names
        assert "result" in BigQueryConnector._count_of.__code__.co_names

    def test_an_empty_result_reports_unknown_rather_than_a_wrong_number(self):
        class _EmptyJob:
            def result(self):
                return self

            def __iter__(self):
                return iter(())

        class _Client:
            def query(self, sql):
                return _EmptyJob()

        c = BigQueryConnector.__new__(BigQueryConnector)
        c._conn = _Client()
        c._dataset = "ds"
        assert c._count_of("customers") == -1


# ---------------------------------------------------------------------------
# A driver that is not installed must degrade legibly, not crash.
# ---------------------------------------------------------------------------


class TestDegradationIsCheckedAgainstTheRealModules:
    """Import the real package, then make it unimportable.

    The existing degradation test only runs on a host with no drivers
    installed — it skips on the host that *has* them, which is the host
    where a regression in the ``except ImportError`` branch would go
    unnoticed. Here the real module is imported first and then blocked,
    so the branch runs against the genuine package on either host.
    """

    @pytest.mark.parametrize(
        "root, connector, uri, driver",
        [
            (
                "snowflake",
                SnowflakeConnector,
                "snowflake://u@acct/db/s",
                "snowflake-connector-python",
            ),
            (
                "google",
                BigQueryConnector,
                "bigquery://project/ds",
                "google-cloud-bigquery",
            ),
            (
                "databricks",
                DatabricksConnector,
                "databricks://tok@host/sql/1.0/warehouses/x",
                "databricks-sql-connector",
            ),
        ],
    )
    def test_blocking_the_import_gives_the_actionable_message(
        self, root, connector, uri, driver, monkeypatch
    ):
        pytest.importorskip(root)  # the real package must exist to block it
        __import__(f"{root}.sql" if root == "databricks" else root)

        for name in list(sys.modules):
            if name == root or name.startswith(root + "."):
                monkeypatch.delitem(sys.modules, name, raising=False)

        class _Blocker:
            def find_spec(self, fullname, path=None, target=None):
                if fullname == root or fullname.startswith(root + "."):
                    raise ImportError(f"No module named {fullname!r}")
                return None

        monkeypatch.setattr(sys, "meta_path", [_Blocker()] + list(sys.meta_path))
        with pytest.raises(SystemExit) as exc:
            connector(uri, "x")
        assert driver in str(exc.value)
        assert "install" in str(exc.value).lower()