"""The engine label and the direction of the CLI<->server link (B0b, B0a).

``_silo_engine`` names the engine a registered silo is backed by, derived from
the URI scheme (or the SQLAlchemy dialect, or a bare path's extension). It is the
field the front's Phase C1 colours and legends by, so its mapping is pinned here
directly — the integration tests prove it end-to-end for the file engines, this
pins every scheme the mapping claims to know, including the ones no local test
silo can register.

Imported from ``mesh_silos.backend.app``, which is heavy (it installs the air-gap
guard, boots the auth store, hydrates project state). That is the layer the
mapping lives in, and the front reads it from the running app, so testing it any
other way would be testing a copy. No state is mutated here.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="fastapi not installed")

import mesh_silos.backend.app as app  # noqa: E402


class TestEngineFromUri:
    @pytest.mark.parametrize(
        ("uri", "engine"),
        [
            ("csv:bank.csv", "csv"),
            ("tsv:bank.tsv", "csv"),
            ("json:crm.json", "json"),
            ("jsonl:crm.jsonl", "json"),
            ("parquet:acc.parquet", "parquet"),
            ("pq:acc.parquet", "parquet"),
            ("xlsx:s.xlsx", "xlsx"),
            ("excel:s.xlsx", "xlsx"),
            ("sqlite:db.sqlite", "sqlite"),
            ("mongodb://h/db", "mongo"),
            ("mongo://h/db", "mongo"),
        ],
    )
    def test_scheme_maps_to_engine(self, uri, engine):
        assert app._silo_engine(uri) == engine

    @pytest.mark.parametrize(
        ("uri", "engine"),
        [
            ("sqlalchemy+postgresql://h/db", "postgres"),
            ("sqlalchemy+postgresql+psycopg://h/db", "postgres"),
            ("sqlalchemy+mysql+pymysql://h/db", "mysql"),
            ("sqlalchemy+mariadb://h/db", "mysql"),
            ("sqlalchemy+mssql+pyodbc://h/db", "mssql"),
            ("sqlalchemy+oracle+oracledb://h/db", "oracle"),
            ("sqlalchemy+duckdb:///f.duckdb", "duckdb"),
            ("sqlalchemy+trino://h/db", "trino"),
            ("sqlalchemy+snowflake://h/db", "snowflake"),
            ("sqlalchemy+bigquery://h/db", "bigquery"),
        ],
    )
    def test_sqlalchemy_dialect_maps_to_engine(self, uri, engine):
        assert app._silo_engine(uri) == engine

    def test_bare_sqlalchemy_uses_the_dsn_dialect(self):
        assert app._silo_engine("sqlalchemy:postgresql://h/db") == "postgres"

    @pytest.mark.parametrize(
        ("uri", "engine"),
        [
            ("data/bank.csv", "csv"),
            ("C:\\data\\bank.csv", "csv"),
            ("data/acc.parquet", "parquet"),
            ("data/s.xlsx", "xlsx"),
            ("data/db.sqlite", "sqlite"),
            ("data/db.sqlite3", "sqlite"),
            ("data/unknown.bin", "unknown"),
            ("noextension", "unknown"),
        ],
    )
    def test_a_bare_path_is_read_as_a_file_not_a_scheme(self, uri, engine):
        """A one-letter 'scheme' is a Windows drive letter, not a connector."""
        assert app._silo_engine(uri) == engine

    def test_file_plus_alias_uses_the_inner_name(self):
        assert app._silo_engine("file+csv:x.csv") == "csv"
        assert app._silo_engine("file+parquet:x.parquet") == "parquet"

    def test_an_unknown_scheme_reports_itself_rather_than_unknown(self):
        """A newly registered connector reports its own name, not 'unknown'."""
        assert app._silo_engine("cassandra://h/ks") == "cassandra"


class TestSiloEngines:
    def test_maps_every_registered_silo_by_name(self):
        state = app._state
        original = state._project
        try:
            state.reset()
            state.project.register_silo("csv:bank.csv", "bank", [])
            state.project.register_silo("sqlalchemy+postgresql://h/db", "warehouse", [])
            assert app._silo_engines() == {"bank": "csv", "warehouse": "postgres"}
        finally:
            state._project = original
