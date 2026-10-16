"""The DSN path parameters, checked against the real driver stacks.

``mesh_silos/connectors/sqlalchemy_connector.py`` declares which query
parameters the driver behind a dialect reads as a **local file**, and
``mesh_silos.backend.app`` governs exactly that set against the data root. A name
missing from the table is a file the boundary stops governing; a name in
the table that the driver does not accept is a declaration that cannot
be true of anything.

Two of those four rows can be checked against the installed libraries
rather than against memory:

* **postgresql** — libpq publishes its own connect-option table, which
  ``psycopg.pq.Conninfo.get_defaults()`` reads straight out of the C
  library via ``PQconndefaults()``. No server, no stub.
* **mysql** — SQLAlchemy itself names the ``ssl`` keys it lifts out of
  the query, in the installed ``mysqldb`` dialect source.

``mssql`` (needs an installed ODBC *driver*, not just pyodbc) and
``oracle`` (cx_Oracle does not build on Python 3.14) cannot be checked
here, and this file says so rather than implying otherwise.

**No database server was contacted.** Nothing in this file opens a
socket; the postgresql check reads libpq's option table, not a
connection.
"""

from __future__ import annotations

import pathlib

import pytest

from mesh_silos.connectors.sqlalchemy_connector import (
    LOCAL_FILE_PARAMS,
    TLS_LOCAL_FILE_PARAMS,
)

#: libpq parameters that name a file but that ``PQconndefaults()`` does
#: not print. libpq keeps ``servicefile`` out of the option table it
#: returns; PostgreSQL documents it as a connection parameter, so it
#: stays declared. Each exception needs its reason, so the list cannot
#: grow quietly into "whatever was not in the table".
_LIBPQ_NOT_IN_THE_TABLE = {
    "servicefile": "documented by PostgreSQL; libpq omits it from PQconndefaults()",
}


def _libpq_options() -> set[str]:
    pq = pytest.importorskip("psycopg.pq")
    return {
        option.keyword.decode()
        for option in pq.Conninfo.get_defaults()
    }


class TestPostgresParametersAgainstLibPq:
    def test_every_declared_name_is_a_real_libpq_option(self):
        """Regression: ``sslcapath`` was declared and is not a libpq
        option at all — it is the MySQL spelling ``ssl_capath``, which
        the mysql row already carries. A driver that does not accept a
        name was never going to read that file, so declaring it made the
        row describe nothing."""
        libpq = _libpq_options()
        declared = LOCAL_FILE_PARAMS["postgresql"]
        phantom = {
            name for name in declared
            if name not in libpq and name not in _LIBPQ_NOT_IN_THE_TABLE
        }
        assert not phantom, (
            f"LOCAL_FILE_PARAMS declares {sorted(phantom)}, which libpq "
            f"does not accept as a connection option"
        )

    def test_no_file_reading_libpq_option_is_missing(self):
        """The direction that matters for a data-governance control.

        Read off libpq's own table, not off the documentation: the five
        options below are the file/directory-reading ones the row did
        not declare, so ``postgresql+psycopg://...?sslcrldir=C:\\...``
        and its four siblings were files the data root never checked.
        """
        libpq = _libpq_options()
        declared = set(LOCAL_FILE_PARAMS["postgresql"])
        reads_a_file = {
            "sslcrldir",        # SSL-Revocation-List-Dir
            "sslkeylogfile",    # SSL-Key-Log-File
            "gsslib",           # GSS-library
            "scram_client_key", # the client's SCRAM secret, in a file
            "scram_server_key", # the server's SCRAM secret, in a file
        }
        # Only assert on names this libpq actually offers, so the test
        # does not fail on an older build that lacks one of them.
        expected = reads_a_file & libpq
        assert expected, "libpq offered none of the file options under test"
        assert not (expected - declared), (
            f"libpq reads {sorted(expected - declared)} as files and "
            "LOCAL_FILE_PARAMS does not declare them"
        )

    def test_the_union_grew_with_the_postgresql_row(self):
        for name in LOCAL_FILE_PARAMS["postgresql"]:
            assert name in TLS_LOCAL_FILE_PARAMS

    def test_sqlalchemy_still_forwards_the_query_verbatim(self):
        """The mechanism the row depends on. If a dialect stops copying
        ``url.query`` into the driver's ``connect()``, these names stop
        being connect arguments and the row's meaning changes."""
        sqlalchemy = pytest.importorskip("sqlalchemy")
        root = pathlib.Path(sqlalchemy.__file__).parent
        forwarded = [
            p for p in list(root.glob("dialects/**/*.py")) + [root / "connectors" / "pyodbc.py"]
            if p.exists()
            and (
                "opts.update(url.query)" in p.read_text(encoding="utf-8", errors="replace")
                or "opts = dict(url.query)" in p.read_text(encoding="utf-8", errors="replace")
            )
        ]
        assert forwarded, "no installed dialect forwards url.query any more"


class TestMysqlParametersAgainstTheInstalledDialect:
    def test_every_declared_ssl_key_is_one_sqlalchemy_actually_lifts(self):
        from sqlalchemy.dialects.mysql import mysqldb

        pytest.importorskip("sqlalchemy")
        source = pathlib.Path(mysqldb.__file__).read_text(encoding="utf-8")
        lifted = {
            name
            for name in LOCAL_FILE_PARAMS["mysql"]
            if f'("{name}", str)' in source or f'("{name}", bool)' in source
        }
        assert {"ssl_ca", "ssl_cert", "ssl_key", "ssl_capath"} <= lifted, (
            f"SQLAlchemy no longer lifts {sorted(lifted)} into the ssl dict: "
            "the mysql row names connect arguments it does not pass on"
        )


class TestDialectRowsWithoutACheckableDriver:
    """Named, with the reason, so the gap is visible instead of implied."""

    def test_mssql_and_oracle_are_documentation_only(self):
        mssql = LOCAL_FILE_PARAMS["mssql"]
        oracle = LOCAL_FILE_PARAMS["oracle"]
        assert mssql and oracle, "both rows must declare something"
        # The ODBC attribute list needs an installed ODBC *driver* to
        # enumerate, and cx_Oracle does not build on Python 3.14. This
        # assertion exists so the two rows cannot be quietly emptied
        # while nothing is able to check them.
        assert "AttachDbFileName" in mssql
        assert "wallet_location" in oracle