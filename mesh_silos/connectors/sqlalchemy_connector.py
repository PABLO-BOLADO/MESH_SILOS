"""SQLAlchemy-based connector — read-only, multi-table, multi-dialect.

Works with Postgres, MySQL, SQL Server, Oracle, SQLite (via URI).
The DSN is supplied as a SQLAlchemy URL and is prefixed with
``sqlalchemy+``: ``sqlalchemy+postgresql+psycopg://...``,
``sqlalchemy+mysql+pymysql://...``, and so on.

**The ``sqlalchemy+`` prefix is not optional.** ``postgresql+psycopg://``
and ``mysql+pymysql://`` on their own raise ``ValueError: No connector
registered``, as does ``mssql+pyodbc://?driver=...``. That was not
obvious: this docstring used to advertise exactly those spellings, and a
reader following it got a ValueError instead of a connection. The
registered schemes are ``sqlalchemy`` and ``sqlalchemy+<dialect>``.

Streaming is supported via ``iter_rows(chunk_size=...)``. ``values``
streams too, and takes an optional ``limit`` that is pushed into the SQL as
a trailing ``LIMIT n`` for the dialects that accept one (see
``_LIMIT_DIALECTS``); elsewhere the caller stops early, which is what the
profiler would have done anyway. The docstring used to claim "server-side
``LIMIT/OFFSET`` or ``KEYSET``" pagination, which the code never had.

Requires the optional dependency ``sqlalchemy`` (>= 1.4). The
connector is *not* imported at package load time; it registers itself
on import. Callers that don't need it pay no cost.

Read-only is enforced twice, because either mechanism alone has a gap.

* **The driver.** ``postgresql_readonly=True`` for PostgreSQL, and
  ``mode=ro`` forced onto every SQLite URL — unconditionally, so a
  ``mode`` in the DSN is overridden rather than honoured — and SQLite
  refuses the write itself rather than a Python hook.
* **The statement hook.** :func:`_refuse_write` fires inside
  ``before_cursor_execute`` for every path that reaches the engine,
  including the introspection SQLAlchemy emits on connect.

The hook classifies with the same :func:`_is_write` the SQLite
connector uses, imported from :mod:`.sqlite_connector`: one copy of
the control, not two that can drift.

Why PRAGMAs are refused by rule, not by name
--------------------------------------------
The previous allow-list matched the PRAGMA *name* and never looked at
the argument, so PRAGMAs SQLite persists into the database file were
classified as reads. Measured on a real silo by sha256 before/after:
``PRAGMA journal_mode=WAL`` rewrote the header and created
``-wal``/``-shm`` sidecars, ``user_version=42`` rewrote it again, and
``application_id`` / ``schema_version`` do the same. A name cannot
decide safety, because most SQLite PRAGMAs have both a read and a
write form. So the rule is structural: **a PRAGMA that assigns is
refused on sight of the ``=``, whatever its name**, and only bare
introspection queries reach the allow-list.
"""

from __future__ import annotations

import logging
from typing import Any, Iterator

from .base import Connector, SiloAsset

logger = logging.getLogger(__name__)

try:
    from sqlalchemy import create_engine, event, inspect, text
    from sqlalchemy.engine import Engine, make_url
except ImportError as exc:  # pragma: no cover - guarded by import side-effect
    raise SystemExit("SQLAlchemy is required for the SQL connector. Install with `uv pip install sqlalchemy`.") from exc

from .registry import register

#: The classifier, the error and the allow-list live in
#: ``sqlite_connector`` so both handles share one implementation;
#: re-exported because callers and the DPIA name them against this one.
from .sqlite_connector import (  # noqa: F401  (re-exported)
    _READ_ONLY_PRAGMAS,
    _WRITE_CAPABLE_PRAGMAS,
    _WRITE_KEYWORDS,
    ReadOnlyViolationError,
    _is_write,
)

#: Engine-level read-only enforcement (v0.7.9). SQLAlchemy expresses
#: read-only sessions two ways and **both** are needed, because neither
#: alone covers every driver: ``postgresql_readonly=True`` is the
#: PostgreSQL dialect's own read-only transaction (strongest where
#: available), and ``sqlite`` cannot do a read-only *transaction* so it
#: is opened ``mode=ro`` at the URI instead — see
#: :func:`_force_readonly_sqlite`.
_READ_ONLY_OPTIONS: dict = {
    "postgresql_readonly": True,
}


#: What a SQLite URL is opened with, whatever the DSN asked for. Both
#: keys are needed: SQLite honours ``mode`` on a ``file:`` URI only
#: when ``uri=true`` is also present, and without either one the whole
#: control is silently a no-op (measured — see
#: :func:`_force_readonly_sqlite`).
_SQLITE_READ_ONLY_QUERY: dict[str, str] = {"mode": "ro", "uri": "true"}


def _query_scalar(query: dict, key: str) -> str | None:
    """One query value as a string, or ``None`` if the key is absent.

    A URL may carry the same key twice (``?mode=ro&mode=rwc``);
    :meth:`~sqlalchemy.engine.URL.update_query_dict` replaces every
    occurrence, but the warning below has to see what was there.
    """
    value = query.get(key)
    if isinstance(value, (tuple, list)):
        value = value[0] if value else None
    return None if value is None else str(value)


def _force_readonly_sqlite(uri: str) -> str:
    """Open a SQLite URL ``mode=ro`` at the driver level. No opt-out.

    ``sqlite:///path`` is read-write as far as SQLite is concerned, so
    the engine-level hook was the only thing refusing a write there;
    adding ``mode=ro`` makes SQLite refuse it first, which is what
    "enforced by the driver" has to mean.

    The database part must become a ``file:`` URI: SQLAlchemy hands it
    to ``sqlite3.connect`` verbatim and only honours the query when
    ``uri=true`` is present, so ``sqlite:///path?mode=ro`` silently
    warns and stays writable (measured). Hence the URL API rather than
    string surgery — the leading slash of ``sqlite:///`` is easy to
    mangle.

    **A ``mode`` supplied by the caller is overridden, not honoured.**
    It used to be skipped, on the reasoning that an explicit mode is
    the operator's choice. Measured on this connector: with
    ``?mode=rwc`` the engine stayed genuinely read-write and a write
    issued on the raw DBAPI handle — which never reaches the
    ``before_cursor_execute`` hook — succeeded and persisted. The hook
    still caught the write afterwards, but that leaves "the driver
    refuses it" a *default* rather than a fact, and one classifier
    widened away from a write into a customer's database through a
    documented URI parameter. A compliance control that an operator can
    switch off with a query string is not a control, so the connector
    overrides it, logs what it overrode, and stays read-only.

    In-memory databases are opened read-only too, as
    ``file::memory:?mode=ro``. They were exempt on the reasoning that
    they have no file to protect, but measured they are just as
    writable and just as pointless here: nothing can put data in a
    database MESH_SILOS is not allowed to write. The read surface is
    unchanged (``assets()`` and a plain ``SELECT`` both still work).
    The cost, stated plainly: the pool falls back from
    ``SingletonThreadPool`` to ``QueuePool``, so every connection is a
    distinct — and necessarily empty — in-memory database.
    """
    try:
        url = make_url(uri)
    except Exception:  # pragma: no cover - let create_engine report it
        return uri
    if url.get_backend_name() != "sqlite":
        return uri

    database = url.database or ""
    if not database:
        # ``sqlite://`` / ``sqlite:///``: SQLAlchemy's in-memory
        # default, which carries no database part to hold the mode.
        database = ":memory:"
    if ":memory:" in database:
        target = "file::memory:"
    elif database.startswith("file:"):
        target = database
    else:
        target = f"file:{database}"

    overridden = {}
    for key, wanted in _SQLITE_READ_ONLY_QUERY.items():
        given = _query_scalar(url.query, key)
        if given is not None and given.strip().lower() != wanted:
            overridden[key] = given
    if overridden:
        logger.warning(
            "MESH_SILOS sqlalchemy: overriding SQLite URI parameter(s) %s with "
            "mode=ro&uri=true. This connector is read-only by contract and "
            "will not open a writable handle whatever the DSN asks for; "
            "the statement guard below remains the second layer.",
            ", ".join(f"{key}={value!r}" for key, value in sorted(overridden.items())),
        )

    return (
        url.set(database=target)
        .update_query_dict(_SQLITE_READ_ONLY_QUERY)
        .render_as_string(hide_password=False)
    )


def _refuse_write(conn, cursor, statement: str, parameters, context, executemany):
    """``before_cursor_execute`` hook: refuse to write, whatever asked.

    Hooked on the engine rather than on this connector's methods, so it
    holds for every path that reaches the engine — including the
    introspection SQLAlchemy emits on connect, which is why the
    allow-list is explicit rather than a blunt "reject anything that
    is not a SELECT". This is the second line, not the only one: it
    classifies text, and text classification is a heuristic.
    """
    if (verb := _is_write(statement)) is not None:
        raise ReadOnlyViolationError(
            f"MESH_SILOS is read-only by contract and refused to execute "
            f"{verb!r}. A data-governance run must never mutate the "
            f"silos it reads; connect with a read-only database role "
            f"as a second layer."
        )
    return None

# ---------------------------------------------------------------------------
# Which query parameters name a local file.
#
# The boundary in ``backend/app.py`` classified this module as ``dsn`` and
# checked only the URL's *database* component, on the reasoning that a
# warehouse DSN has no local file in it. That is true of the database and
# false of the query string: SQLAlchemy copies every query parameter into
# the driver's ``connect()`` without validating it
# (``dialects/postgresql/_psycopg_common.py`` does ``opts.update(url.query)``;
# ``connectors/pyodbc.py`` does the same and then renders the result as an
# ODBC connection string). The DBAPI behind the DSN then reads whatever the
# parameter says, so
# ``sqlalchemy+postgresql://host/db?sslkey=/home/user/client.key`` asks
# psycopg2 to open a file outside the data root through the one branch that
# was exempt from checking — the same shape as the ``credentials_path`` hole,
# one layer down and in a different module.
#
# The parameters are declared here, next to the ``create_engine`` call that
# hands them over, and ``backend.app`` governs exactly what this table names.
# This is not documentation: a parameter read by a driver and absent from
# this table is a parameter the data root does not check, and
# ``tests/integration/test_tls_path_boundary.py`` fails.
#
# Keyed by *dialect*, not by registered scheme, because the registered
# ``sqlalchemy:`` scheme takes the dialect from the DSN remainder
# (``sqlalchemy:postgresql://...``); the table is looked up by that dialect,
# so a scheme can never widen or narrow what the driver reads.
#
# **What each entry is, and how far it was established.** The *forwarding*
# is established from the installed SQLAlchemy sources — that it passes the
# name to the driver unexamined — which is the mechanism. The *list* was
# documentation, and is now partly measurement: with psycopg installed, the
# libpq row was checked against libpq's own option table (see below), and the
# mysql row against the ``ssl`` keys the installed ``mysqldb`` dialect lifts
# out of the query. Two rows are still documentation only and are asserted
# as such: ``mssql`` (the ODBC attribute list is not enumerable without an
# installed ODBC driver, and pyodbc needs one) and ``oracle`` (cx_Oracle
# does not build on Python 3.14, so its ``connect()`` signature could not
# be read at all). Nothing here is a read against a running server, and no
# test claims otherwise.
# ---------------------------------------------------------------------------

#: dialect -> query parameters the driver behind it reads as a local file.
#: ``sqlite`` is listed with none, deliberately: an absent dialect would be
#: indistinguishable from an undeclared module, and its accepted parameters
#: are a fixed non-path list (``uri``, ``timeout``, ``isolation_level``,
#: ``detect_types``, ``check_same_thread``, ``cached_statements``).
LOCAL_FILE_PARAMS: dict[str, tuple[str, ...]] = {
    # libpq. Measured against libpq itself rather than remembered: the
    # option table was read with ``PQconndefaults()`` through psycopg
    # (``psycopg.pq.Conninfo.get_defaults()``), which returned 50 real
    # connect options on this host. Every name declared here is in that
    # table with one deliberate exception:
    #
    #   * ``servicefile`` names the service definition and is a documented
    #     libpq parameter, but libpq keeps it out of the option table
    #     ``PQconndefaults`` prints. Kept anyway: a name the enumeration
    #     cannot see is a name the boundary must not stop governing.
    #
    # Two changes came out of reading the table rather than the docs.
    # ``sslcapath`` was declared here and is **not** a libpq option at
    # all — it is the MySQL spelling ``ssl_capath``, which the mysql
    # entry below already carries — so it is gone. And five options
    # libpq really does read as files were missing: ``sslcrldir`` (CRL
    # directory), ``sslkeylogfile`` (TLS key log), ``gsslib`` (GSSAPI
    # library) and the two ``scram_*_key`` files. They are declared now.
    # ``passfile`` names the .pgpass file.
    "postgresql": (
        "sslcert", "sslkey", "sslrootcert", "sslcrl", "sslcrldir",
        "sslkeylogfile", "gsslib", "scram_client_key", "scram_server_key",
        "passfile", "servicefile",
    ),
    # mysqlclient / PyMySQL. The first four are the ``ssl_*`` keys
    # SQLAlchemy itself lifts into the driver's ``ssl`` dict
    # (dialects/mysql/mysqldb.py); ``unix_socket`` and ``read_default_file``
    # are local paths the DBAPI opens too.
    "mysql": (
        "ssl_ca", "ssl_cert", "ssl_key", "ssl_capath", "ssl_crl",
        "unix_socket", "read_default_file",
    ),
    # ODBC. The dialect renders unrecognised parameters straight into the
    # connection string, so the ODBC attribute list — not SQLAlchemy — is the
    # surface. ``Certificate``/``ClientCertificate`` name a client
    # certificate file and ``AttachDbFileName`` names a database file to
    # attach. This entry is the least complete of the four and is asserted
    # as such: see the module's honesty note in the test.
    "mssql": (
        "Certificate", "ClientCertificate", "AttachDbFileName",
    ),
    # python-oracledb / cx_Oracle: wallet and configuration directories.
    "oracle": (
        "wallet_location", "config_dir", "pki_dir", "secrets_dir",
        "cclass_dir",
    ),
    "sqlite": (),
}

#: The union of every declared name, used for a dialect that is not in
#: :data:`LOCAL_FILE_PARAMS`. The bare ``sqlalchemy:`` scheme lets the
#: caller pick any dialect SQLAlchemy knows, so an unknown one cannot be
#: treated as "reads no local file" — that is the assumption this whole
#: table exists to stop making. Governing the union for an unlisted
#: dialect costs nothing legitimate: every name in it is a path in the
#: driver that accepts it, and a driver that does not accept a name was
#: never going to read the file.
TLS_LOCAL_FILE_PARAMS: tuple[str, ...] = tuple(
    sorted({name for names in LOCAL_FILE_PARAMS.values() for name in names})
)


class SQLAlchemyConnector:
    """Wraps any SQLAlchemy-supported database in read-only mode.

    Uses ``execution_options(stream_results=True, max_row_buffer=...)``
    when available (psycopg / pg8000 / asyncpg) so ``iter_rows`` and
    ``values`` are constant-memory streams.
    """

    def __init__(self, uri: str, silo_name: str) -> None:
        # SQLAlchemy URLs of the form ``sqlalchemy+<dialect>://...`` are
        # accepted as a convenience for the CLI.
        #
        # v0.7.9: this only stripped the bare ``sqlalchemy:`` prefix, so
        # the documented ``sqlalchemy+postgresql://`` form produced
        # ``NoSuchModuleError: Can't load plugin:
        # sqlalchemy+postgresql``. The scheme names people actually type
        # did not work.
        for prefix in ("sqlalchemy+", "sqlalchemy:"):
            if uri.startswith(prefix):
                uri = uri[len(prefix):]
                break

        # v0.7.9: read-only is now actually enforced.
        #
        # The previous code carried the comment "Force read-only at the
        # engine level when possible" and then called plain
        # ``create_engine(uri)`` — which enforces nothing. An audit
        # reached the engine through ``_engine`` and ran INSERT, UPDATE
        # and DROP against a live database.
        #
        # "The product never writes to the data it reads" is a
        # statutory claim this tool makes to its users, and it was
        # resting on a comment. An engine-level guard closes the path:
        # it fires inside the driver, so it holds even for code that
        # bypasses this class.
        #
        # SQLite engines are additionally opened ``mode=ro``, because
        # ``sqlite:///path`` is a read-write database as far as SQLite
        # is concerned and a text classifier is a heuristic while the
        # driver is a fact. Forced unconditionally: a ``mode`` in the
        # DSN is overridden, not honoured — see
        # :func:`_force_readonly_sqlite`, which is the whole of the
        # second layer for SQLite.
        self._engine: Engine = create_engine(
            _force_readonly_sqlite(uri),
            future=True,
            echo=False,
            execution_options=_READ_ONLY_OPTIONS,
        )
        event.listen(self._engine, "before_cursor_execute", _refuse_write)

        self._silo = silo_name
        self._uri = uri

    #: Schemas every dialect keeps for itself. Enumerating them would list
    #: ``pg_catalog`` next to the operator's tables — noise an auditor has to
    #: be told to ignore. Their contents are never a business silo.
    #: ``main``/``temp`` are SQLite's; excluding them keeps a
    #: ``sqlalchemy+sqlite://`` silo reporting the same namespace-free assets
    #: as the dedicated ``sqlite:`` connector, rather than tagging everything
    #: ``main``.
    _SYSTEM_SCHEMAS: frozenset[str] = frozenset(
        {
            "information_schema",
            "pg_catalog",
            "pg_toast",
            "mysql",
            "performance_schema",
            "sys",
            "main",
            "temp",
        }
    )

    @staticmethod
    def _qualify(
        preparer: Any, asset: str, schema: str = "", catalog: str = ""
    ) -> str:
        """Quote ``[catalog.]schema.asset`` part by part via the dialect.

        Each part is quoted by the engine's own ``identifier_preparer``
        (Postgres/SQLite double quotes, MySQL backticks, MSSQL brackets), so a
        name a real schema uses is read rather than skipped, and the dotted
        join cannot be smuggled into a single unquoted identifier.
        """
        parts = [p for p in (catalog, schema, asset) if p]
        return ".".join(preparer.quote(p) for p in parts)

    def assets(self) -> list[SiloAsset]:
        # v0.6.1 bug fix: this used ``self._engine.dialect.inspector``,
        # which does not exist on a SQLAlchemy 2.x dialect, and passed
        # the Connection *positionally* to ``get_table_names`` — whose
        # first positional parameter is ``schema``, not a bind. The
        # result was an ``AttributeError`` on every database, so
        # ``assets()`` had never worked: the quote guard below was
        # unreachable code. Reflect through the engine-level inspector.
        #
        # v0.8.64: enumerate **every schema and every view**, not just the
        # connection's default schema. A warehouse routinely holds
        # ``ventas.orders`` and ``staging.orders``; the old single call to
        # ``get_table_names()`` returned neither distinctly — it returned the
        # default schema's tables (so the second was invisible) with no schema
        # on the asset, so even the tables it did return lost their namespace.
        insp = inspect(self._engine)
        try:
            named = [
                s
                for s in insp.get_schema_names()
                if s and s not in self._SYSTEM_SCHEMAS
            ]
        except Exception:
            # A dialect with no schema concept (SQLite via SQLAlchemy) raises
            # or returns []; the default schema alone is the whole database.
            named = []
        schemas: list[str] = named or [""]

        out: list[SiloAsset] = []
        seen: set[tuple[str, str]] = set()
        for schema in schemas:
            for kind, getter in (("table", insp.get_table_names), ("view", insp.get_view_names)):
                try:
                    names = getter(schema=schema or None)
                except Exception:
                    # A dialect that cannot reflect one namespace must not cost
                    # the operator the rest of the database.
                    continue
                for t in names:
                    if (schema, t) in seen:
                        continue
                    seen.add((schema, t))
                    try:
                        cols = insp.get_columns(t, schema=schema or None)
                    except Exception:
                        continue
                    col_names = tuple(c["name"] for c in cols)
                    count = -1
                    try:
                        with self._engine.connect() as conn:
                            target = self._qualify(
                                conn.dialect.identifier_preparer, t, schema
                            )
                            count = int(
                                conn.execute(
                                    text(f"SELECT COUNT(*) FROM {target}")
                                ).scalar()
                                or -1
                            )
                    except Exception:
                        count = -1
                    out.append(
                        SiloAsset(
                            silo=self._silo,
                            name=t,
                            kind=kind,
                            columns=col_names,
                            location=self._uri,
                            row_count=count,
                            schema=schema,
                        )
                    )
        return out

    def iter_rows(
        self,
        asset: str,
        *,
        schema: str = "",
        catalog: str = "",
        chunk_size: int = 10_000,
    ) -> Iterator[dict[str, Any]]:
        with self._engine.connect() as conn:
            target = self._qualify(conn.dialect.identifier_preparer, asset, schema, catalog)
            result = conn.execution_options(stream_results=True).execute(
                text(f"SELECT * FROM {target}")
            )
            while True:
                rows = result.fetchmany(chunk_size)
                if not rows:
                    break
                keys = result.keys()
                for row in rows:
                    yield dict(zip(keys, row))

    #: Dialects whose SQL takes a trailing ``LIMIT n``. Anything not listed
    #: is read un-limited and the caller stops early: a wrong limit clause is
    #: a broken query, and a broken query is worse than a slow one. Extend
    #: this only with a dialect whose ``LIMIT`` you have actually run.
    _LIMIT_DIALECTS: frozenset[str] = frozenset(
        {"postgresql", "mysql", "mariadb", "sqlite", "duckdb", "snowflake", "redshift"}
    )

    def values(
        self,
        asset: str,
        column: str,
        *,
        schema: str = "",
        catalog: str = "",
        chunk_size: int = 10_000,
        limit: int | None = None,
    ) -> Iterator[Any]:
        with self._engine.connect() as conn:
            preparer = conn.dialect.identifier_preparer
            target = self._qualify(preparer, asset, schema, catalog)
            quoted_column = preparer.quote(column)
            sql = f"SELECT {quoted_column} FROM {target}"
            if limit is not None and conn.dialect.name in self._LIMIT_DIALECTS:
                # ``int()`` coerces, so the value cannot reach the text as
                # anything but a number.
                sql += f" LIMIT {int(limit)}"
            result = conn.execution_options(stream_results=True).execute(text(sql))
            while True:
                rows = result.fetchmany(chunk_size)
                if not rows:
                    break
                for (v,) in rows:
                    yield v

    def close(self) -> None:
        self._engine.dispose()

    @property
    def silo_name(self) -> str:
        return self._silo


def _factory(uri: str, name: str) -> Connector:
    return SQLAlchemyConnector(uri, name)


register("sqlalchemy", _factory)
register("sqlalchemy+postgresql", _factory)
register("sqlalchemy+mysql", _factory)
register("sqlalchemy+mssql", _factory)
register("sqlalchemy+oracle", _factory)