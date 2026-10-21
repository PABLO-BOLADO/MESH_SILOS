"""SQLAlchemy-based connector — read-only, multi-table, multi-schema.

One connector, every database SQLAlchemy can speak to: PostgreSQL, MySQL and
MariaDB, SQL Server, Oracle, SQLite, Trino and Presto, and DuckDB. Redshift,
CockroachDB, MemSQL and TiDB need no row of their own — they speak one of those
wire protocols, so ``sqlalchemy+postgresql+psycopg://…`` reaches Redshift and
``sqlalchemy+mysql+pymysql://…`` reaches MariaDB. The full list with the driver
each dialect needs, and whether it is installed *here*, is
:func:`dialect_support`; it is reported by ``GET /healthz/deep`` under
``sql_dialects``.

The DSN is a SQLAlchemy URL prefixed with ``sqlalchemy+``:
``sqlalchemy+postgresql+psycopg://…``, ``sqlalchemy+mysql+pymysql://…``,
``sqlalchemy+trino://…``, ``sqlalchemy+duckdb:///file.duckdb``.

**The ``sqlalchemy+`` prefix is not optional.** ``postgresql+psycopg://``
and ``mysql+pymysql://`` on their own raise ``ValueError: No connector
registered``, as does ``mssql+pyodbc://?driver=...``. That was not
obvious: this docstring used to advertise exactly those spellings, and a
reader following it got a ValueError instead of a connection. The
registered schemes are ``sqlalchemy`` and ``sqlalchemy+<dialect>``.

Making that failure legible is deliberate work, because a dialect needs **two**
separate packages and the raw errors name neither:

* ``NoSuchModuleError: Can't load plugin: sqlalchemy.dialects:trino`` means the
  *dialect* is missing — ``uv pip install sqlalchemy-trino``;
* ``ModuleNotFoundError: No module named 'pyodbc'`` means the *driver* is
  missing — ``uv pip install pyodbc``.

Both are rewritten into a sentence naming the package, the
``mesh-silos[…]`` extra that installs it, and the fact that the connector
itself is fine. The translation is deliberately narrow: only those two
"something is not installed" failures are touched, so a malformed URL or an
unreachable host keeps its own error. See :func:`_missing_driver_hint` and
:func:`_missing_dialect_hint`.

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

import importlib.util
import logging
from dataclasses import replace
from typing import Any, Iterator

from .base import Connector, SiloAsset

logger = logging.getLogger(__name__)

try:
    from sqlalchemy import create_engine, event, inspect, text
    from sqlalchemy.engine import Engine, make_url
except ImportError as exc:  # pragma: no cover - guarded by import side-effect
    raise SystemExit("SQLAlchemy is required for the SQL connector. Install with `uv pip install sqlalchemy`.") from exc

from .registry import register

# ---------------------------------------------------------------------------
# Which dialects this connector claims, and what each one needs installed.
#
# This table is a *claim about the product*, not a copy of SQLAlchemy's
# dialect->DBAPI defaults, and the distinction matters. It exists to answer two
# questions SQLAlchemy cannot answer well:
#
#   1. "Trino is not working" — the failure is one of two bare messages that name
#      nothing installable:
#          NoSuchModuleError: Can't load plugin: sqlalchemy.dialects:trino
#          ModuleNotFoundError: No module named 'pyodbc'
#      Neither says which package to install, which extra installs it, or that
#      the connector itself is fine. An operator at 3 a.m. gets a bare name and
#      no next step.
#   2. "Which warehouses can this installation actually reach *right now*?" —
#      a question with no answer at all before this table, because both the
#      dialect plugin and the DBAPI are chosen at ``create_engine`` time.
#
# Two things must be present for a dialect to work, and they are **separate
# packages**:
#
#   * the **dialect**, which either ships with SQLAlchemy core (postgresql,
#     mysql, mssql, oracle, sqlite) or comes from a plugin distribution
#     (``trino`` -> ``sqlalchemy-trino``, ``duckdb`` -> ``duckdb-engine``); its
#     absence raises ``NoSuchModuleError``;
#   * the **DBAPI** (``psycopg``, ``pymysql``, ``pyodbc``, ``trino`` …); its
#     absence raises ``ModuleNotFoundError``.
#
# **Which dialects are listed, and why the cloud ones are not.** Only the seven
# whose plugin package is a fact rather than a recollection. ``snowflake``,
# ``bigquery`` and ``databricks`` would each need a plugin name asserted from
# memory (``sqlalchemy-bigquery``? the dialect inside
# ``databricks-sql-connector``?), and neither could be checked on this host
# because none is installed. Naming a package you have not verified is how an
# error message turns into a wrong instruction, so they are absent from this
# table and are answered generically instead — see
# :func:`_missing_dialect_hint`, which points at the dedicated
# ``snowflake://`` / ``bigquery://`` / ``databricks://`` connectors that
# ``cloud.py`` registers and that *are* verifiable here.
#
# Keyed by **dialect**, because the registered scheme is either ``sqlalchemy``
# or ``sqlalchemy+<anything>`` and the dialect is what ``create_engine`` acts
# on. ``drivers`` lists the DBAPI modules SQLAlchemy may pick for that dialect,
# in its own preference order; a dialect is usable when the plugin loads and at
# least one driver imports. A dialect is never *refused* on the strength of this
# table — SQLAlchemy still resolves the driver and this table only explains the
# failure — so a driver added to SQLAlchemy after this table was written still
# works.
#
# The extra names must exist in ``pyproject.toml``, and the plugin packages must
# be the ones those extras install; tests assert both, so a message cannot tell
# an operator to install something that is not published.
# ---------------------------------------------------------------------------

_DIALECTS: dict[str, dict[str, Any]] = {
    "postgresql": {
        "dialect_package": "",  # ships with SQLAlchemy core
        "drivers": ("psycopg", "psycopg2", "pg8000", "asyncpg"),
        # Redshift speaks the Postgres wire protocol, so it is reached here and
        # has no scheme of its own. Recorded because the docstring once showed
        # ``redshift://`` as copyable and it raised "No connector registered".
        "also_reaches": ("redshift", "cockroachdb"),
        "extra": "postgres",
    },
    "mysql": {
        "dialect_package": "",  # core
        "drivers": ("MySQLdb", "pymysql", "mysqlconnector", "mariadb"),
        "also_reaches": ("mariadb", "memsql", "tidb"),
        "extra": "mysql",
    },
    "mssql": {
        "dialect_package": "",  # core
        "drivers": ("pyodbc", "pymssql"),
        "also_reaches": ("azure-synapse",),
        "extra": "mssql",
    },
    "oracle": {
        "dialect_package": "",  # core
        "drivers": ("oracledb", "cx_Oracle"),
        "also_reaches": (),
        "extra": "oracle",
    },
    "sqlite": {
        "dialect_package": "",  # core
        # stdlib, so always present; listed so the report has no hole in it.
        "drivers": ("sqlite3",),
        "also_reaches": (),
        "extra": "",
    },
    "trino": {
        "dialect_package": "sqlalchemy-trino",
        "drivers": ("trino",),
        "also_reaches": ("presto",),
        "extra": "trino",
    },
    # ``duckdb`` is deliberately **absent** from this table as of v0.8.68.
    # It used to be here via ``duckdb-engine``, and that was the defect: the
    # driver emulates PostgreSQL, its column query references
    # ``pg_catalog.pg_collation``, DuckDB no longer exposes that table, and
    # ``assets()`` swallowed the per-table raise — so ``sqlalchemy+duckdb://``
    # registered a silo with zero tables and no error `[M]`. DuckDB now has a
    # native connector (``mesh_silos/connectors/duckdb_connector.py``) that
    # registers the same URI scheme explicitly, so the registry never routes it
    # here and no SQLAlchemy plugin is involved. Keeping a row for it would make
    # this table claim a distribution ``[duckdb]`` no longer installs, which is
    # exactly what ``test_every_plugin_dialect_is_installed_by_its_own_extra``
    # rejects.
}

#: Import module name -> the distribution that provides it. Only the ones whose
#: module name is not the install name need an entry; everything else installs
#: under its own name, which is what the message falls back to.
_MODULE_PACKAGES: dict[str, str] = {
    "MySQLdb": "mysqlclient",
    "mysqlconnector": "mysql-connector-python",
    "cx_Oracle": "cx-oracle",
}

#: Import module name -> dialect, for the reverse lookup the error needs.
_MODULE_DIALECTS: dict[str, str] = {
    module: dialect
    for dialect, spec in _DIALECTS.items()
    for module in spec["drivers"]
}


def driver_is_available(module: str) -> bool:
    """Whether ``module`` can be imported, without importing it.

    ``find_spec`` rather than ``import_module``: importing a DBAPI is not free
    (``cx_Oracle`` and ``snowflake.connector`` both do real work at import
    time) and this is called for a report, where a side effect would be a
    surprise.
    """
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        # A dotted name whose parent is absent raises rather than returning
        # None; both mean "not importable".
        return False


def _dialect_plugin_installed(dialect: str) -> bool:
    """Whether the *SQLAlchemy dialect* for ``dialect`` can be loaded.

    A core dialect needs no plugin; a plugin dialect needs its distribution
    installed, and the only honest way to ask is to let SQLAlchemy resolve it.
    Failure is not an exception out of here — this is a report.
    """
    from sqlalchemy.dialects import registry as _registry

    try:
        _registry.load(dialect)
        return True
    except Exception:  # noqa: BLE001 - any failure means "cannot load it"
        return False


def dialect_support() -> dict[str, dict[str, Any]]:
    """Per dialect: is it usable here, and what would make it so.

    Returns a dict keyed by dialect with ``available`` (bool), ``dialect``
    (installed / missing), ``drivers``, ``installed``, ``missing``, ``package``
    (the DBAPI to install when none is present), ``plugin_package`` (the
    SQLAlchemy dialect distribution when it is not core), ``extra`` (the
    ``mesh-silos[...]`` extra) and ``also_reaches``.

    This is a *report*: it decides nothing, and a dialect marked unavailable is
    still handed to SQLAlchemy, so a driver this table does not know about still
    works.
    """
    report: dict[str, dict[str, Any]] = {}
    for dialect, spec in sorted(_DIALECTS.items()):
        installed = [m for m in spec["drivers"] if driver_is_available(m)]
        missing = [m for m in spec["drivers"] if m not in installed]
        plugin = spec["dialect_package"]
        plugin_ok = _dialect_plugin_installed(dialect)
        report[dialect] = {
            "available": plugin_ok and bool(installed),
            "dialect": "core" if not plugin else ("installed" if plugin_ok else "missing"),
            "plugin_package": plugin,
            "drivers": list(spec["drivers"]),
            "installed": installed,
            "missing": missing,
            "package": _MODULE_PACKAGES.get(spec["drivers"][0], spec["drivers"][0]),
            "extra": spec["extra"],
            "also_reaches": list(spec["also_reaches"]),
        }
    return report


def unavailable_dialects() -> dict[str, str]:
    """Dialects that cannot be used on this installation, and why.

    The shape of :func:`~mesh_silos.connectors.unavailable_schemes` so both can
    be reported side by side: keys are dialects, values are one-line reasons
    naming the package that would fix it.
    """
    reasons: dict[str, str] = {}
    for dialect, info in dialect_support().items():
        if info["available"]:
            continue
        if info["dialect"] == "missing":
            reasons[dialect] = (
                f"missing the SQLAlchemy dialect distribution "
                f"{info['plugin_package']!r}"
            )
        else:
            reasons[dialect] = (
                f"missing a database driver (tried {', '.join(info['drivers'])}; "
                f"install {info['package']!r})"
            )
    return reasons


def _installation_hint(dialect: str, *, drivers: bool = True) -> str:
    """What must be installed for ``dialect``, as complete sentences.

    ``drivers=False`` omits the *list of acceptable drivers*, for the caller that
    is already reporting a missing one — the first draft stated the driver
    requirement twice, and a message that repeats itself reads as two problems.
    The ``mesh-silos[…]`` extra is still named either way, because it is the one
    instruction that works without knowing which driver to pick.
    """
    spec = _DIALECTS.get(dialect)
    if spec is None:
        return ""
    extra = spec["extra"]
    extra_install = f'`uv pip install "mesh-silos[{extra}]"`' if extra else ""

    lines = []
    if spec["dialect_package"]:
        lines.append(
            f"Install the dialect with `uv pip install {spec['dialect_package']}`"
            + (f" or {extra_install}" if extra_install else "")
            + "."
        )
    if drivers:
        lines.append(
            f"It also needs a database driver; install any of {', '.join(spec['drivers'])}."
        )
        if extra_install:
            lines.append(f"{extra_install} brings one.")
    elif extra_install:
        lines.append(
            f"The quickest fix is {extra_install}, which installs a suitable driver"
            + (" and the dialect together." if spec["dialect_package"] else ".")
        )
    if spec["also_reaches"]:
        lines.append(
            f"{dialect} also reaches {', '.join(spec['also_reaches'])}, which speak "
            f"the same protocol and need no connector of their own."
        )
    return " ".join(lines)


def _missing_driver_hint(exc: BaseException) -> str | None:
    """Turn a missing **DBAPI** into the sentence an operator needs.

    SQLAlchemy raises the DBAPI's own import error, so the only machine-readable
    thing in it is ``exc.name`` — the module that could not be found. Everything
    else in the message is the interpreter's. This maps that module back to the
    dialect, the distribution and the extra, and returns ``None`` when the
    failure is not a known driver, so the caller re-raises rather than disguising
    a real error.

    ``exc.name`` can be ``None`` (a bare ``ImportError``) or a *parent* package
    (``google.cloud`` rather than ``google.cloud.bigquery``), so the lookup walks
    both directions; a parent that is absent means the child is too.
    """
    name = getattr(exc, "name", None)
    if not isinstance(name, str) or not name:
        return None

    dialect = _MODULE_DIALECTS.get(name)
    if dialect is None:
        for known, known_dialect in _MODULE_DIALECTS.items():
            if known.startswith(f"{name}.") or name.startswith(f"{known}."):
                dialect, name = known_dialect, known
                break
    if dialect is None:
        return None

    package = _MODULE_PACKAGES.get(name, name)
    return (
        f"The {dialect!r} dialect needs a database driver that is not installed "
        f"(no module named {name!r}). Install it with `uv pip install {package}`. "
        f"{_installation_hint(dialect, drivers=False)} "
        f"The connector itself is installed and working; only the driver is missing."
    )


def _missing_dialect_hint(exc: BaseException) -> str | None:
    """Turn SQLAlchemy's "can't load plugin" into an actionable sentence.

    Raised when the **dialect** is absent, which is a different failure from a
    missing DBAPI and a different fix: ``sqlalchemy+trino://`` needs
    ``sqlalchemy-trino`` installed even when ``trino`` itself is present.

    ``NoSuchModuleError``'s message is ``Can't load plugin:
    sqlalchemy.dialects:trino`` and the dialect is its last segment, so it is
    parsed rather than pattern-matched per dialect. When the dialect is not one
    this table claims, but a **dedicated connector** is registered for the same
    name, the message says so: ``sqlalchemy+snowflake://`` fails here while
    ``snowflake://`` works, and that is the useful thing to be told.
    """
    message = str(exc)
    if "sqlalchemy.dialects:" not in message:
        return None
    dialect = message.rsplit(":", 1)[-1].strip()
    if not dialect:
        return None

    if dialect in _DIALECTS:
        return (
            f"The {dialect!r} dialect is not installed as a SQLAlchemy plugin "
            f"(SQLAlchemy answered {message!r}). {_installation_hint(dialect)}"
        )

    from .registry import registered_schemes

    if dialect in registered_schemes():
        return (
            f"SQLAlchemy has no {dialect!r} dialect on this installation "
            f"({message!r}), but MESH_SILOS does have a dedicated {dialect!r} "
            f"connector — register the silo as `{dialect}://…` instead of "
            f"`sqlalchemy+{dialect}://…`, and no SQLAlchemy plugin is needed."
        )
    return None


def _create_engine_or_explain(uri: str) -> Engine:
    """``create_engine``, with a missing dialect or driver explained.

    Deliberately narrow. Only the two "something is not installed" failures are
    translated, and the second only when the dialect maps to something this
    module can name. Every other failure — a malformed URL, an unreachable host,
    bad credentials — keeps its own exception, because rewriting an error you do
    not understand into an error you do is how a message becomes a lie.

    The original exception is preserved as ``__cause__`` either way.
    """
    from sqlalchemy.exc import NoSuchModuleError

    try:
        return create_engine(
            _force_readonly_sqlite(uri),
            future=True,
            echo=False,
            execution_options=_READ_ONLY_OPTIONS,
        )
    except NoSuchModuleError as exc:
        hint = _missing_dialect_hint(exc)
        if hint is None:
            raise
        raise NoSuchModuleError(hint) from exc
    except ImportError as exc:
        hint = _missing_driver_hint(exc)
        if hint is None:
            raise
        raise ImportError(hint) from exc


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
# The boundary in ``mesh_silos/backend/app.py`` classified this module as ``dsn`` and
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
# hands them over, and ``mesh_silos.backend.app`` governs exactly what this table names.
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

#: Above this many tables, :meth:`SQLAlchemyConnector.assets` stops taking a
#: ``COUNT(*)`` per table and reports the counts as unavailable instead.
#:
#: A number, and it is a policy rather than a finding, so it is named and
#: documented rather than buried in the method. The cost being avoided is one
#: full table scan per table: on a three-thousand-table warehouse that is the
#: difference between ``POST /api/silos`` answering in seconds and answering in
#: minutes, and the counts are decoration — nothing in the pipeline reads an
#: asset's ``row_count`` to decide anything (the profiler counts the rows it
#: samples, and the promotion rules read the *signature*).
#:
#: Below the line the behaviour is exactly what it always was, so a fixture, a
#: SQLite file or an ordinary project is unaffected. When it is exceeded,
#: ``extras["row_count_deferred"]`` marks every asset, because "we chose not to
#: count" and "the table is empty" must not look the same on a screen.
_ROW_COUNT_MAX_ASSETS = 200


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
        #
        # v0.8.64: a missing DBAPI is explained instead of dumped. This is
        # where an operator's "Trino is broken" actually lands, and the raw
        # failure is ``ModuleNotFoundError: No module named 'trino'`` — which
        # does not say that the fix is to install ``trino``, nor that the
        # connector is fine. See :func:`_missing_driver_hint`.
        self._engine: Engine = _create_engine_or_explain(uri)
        event.listen(self._engine, "before_cursor_execute", _refuse_write)

        self._silo = silo_name
        self._uri = uri
        #: Everything :meth:`assets` asked the catalogue for and did not get.
        #: Reset by every ``assets()`` call, because it describes *that* run.
        #: See :meth:`diagnostics` for the contract this exists to keep.
        self._unreadable: list[dict[str, Any]] = []
        #: ``(namespace, kind)`` lookups that came back successfully. The
        #: discriminator that makes an empty ``assets()`` list honest: zero
        #: successes means nothing was ever enumerated, so ``unreadable`` must
        #: say why; a non-zero count means the database answered "nothing here".
        self._enumerated: int = 0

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

    #: Of the names above, the ones that are only "system" when they arrive
    #: **unqualified**. SQLite has one file and two schemas (``main``,
    #: ``temp``), so both words mean the whole database is elsewhere; a dialect
    #: that qualifies schemas by catalog reports the same words as
    #: ``<catalog>.main``, where they are the operator's own data.
    _SYSTEM_NAMES_UNQUALIFIED_ONLY: frozenset[str] = frozenset({"main", "temp"})

    #: Catalogs that hold nothing but the engine's bookkeeping. Matched on the
    #: **first** segment, because that is where a dialect puts the catalog.
    _SYSTEM_CATALOGS: frozenset[str] = frozenset({"system", "temp"})

    @classmethod
    def _is_system_namespace(cls, name: str) -> bool:
        """Whether ``name`` is a namespace the database keeps for itself.

        Written because comparing qualified names against a set of bare ones
        gets both answers wrong at once `[M]`. A dialect that reports
        ``system.information_schema`` and ``analitica.main`` hits
        ``_SYSTEM_SCHEMAS`` as *no match* for the first (so the system catalog is
        enumerated and its internals surface as the operator's tables) and as
        *no match* for the second (accidentally right). The mirror-image rule —
        "compare the last segment only" — fixes the first and breaks the second,
        because ``analitica.main`` is where this database's tables live.

        So the rule has three clauses, and each one answers a different
        question:

        * first segment in :attr:`_SYSTEM_CATALOGS` → the whole subtree is the
          engine's bookkeeping (``system.*``, ``temp.*``);
        * unqualified and in :attr:`_SYSTEM_NAMES_UNQUALIFIED_ONLY` → SQLite's
          ``main``/``temp``, where the word means "there is only one file";
        * last segment in :attr:`_SYSTEM_SCHEMAS` minus those two words →
          ``information_schema``, ``pg_catalog``, ``pg_toast``, ``sys``, which
          are unambiguous in any position.
        """
        parts = [p for p in (name or "").split(".") if p]
        if not parts:
            return True
        lowered = [p.lower() for p in parts]
        if lowered[0] in cls._SYSTEM_CATALOGS:
            return True
        if len(lowered) == 1 and lowered[0] in cls._SYSTEM_NAMES_UNQUALIFIED_ONLY:
            return True
        unambiguous = cls._SYSTEM_SCHEMAS - cls._SYSTEM_NAMES_UNQUALIFIED_ONLY
        return lowered[-1] in unambiguous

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
        #
        # v0.8.64: row counts are **deferred above a threshold**, because one
        # ``SELECT COUNT(*)`` per table is what makes a warehouse unusable.
        # Reflection of a few thousand tables takes a moment; counting them is a
        # full scan each, so registering a 3,000-table silo spent minutes doing
        # work no caller had asked for — ``POST /api/silos`` blocked on it and
        # the operator saw a spinner. Below :data:`_ROW_COUNT_MAX_ASSETS` the
        # counts are taken as before, so nothing changes for a fixture, a SQLite
        # file or an ordinary project; above it they are left at ``-1`` (the
        # honest "not reported") and ``extras["row_count_deferred"]`` says the
        # deferral was a policy and not a failure. :meth:`count_rows` fetches a
        # single count on demand.
        insp = inspect(self._engine)
        # v0.8.68: *"I could not read it"* must never be indistinguishable from
        # *"it does not exist"*. Three ``except Exception: continue`` blocks used
        # to drop work here without a trace, so in a real Postgres a table whose
        # ``get_columns`` failed simply **vanished from the map** and the product
        # reported a clean run. That is the same defect ``row_count_deferred``
        # already solved for counts, and it is worth naming: a silent empty list
        # is the most expensive thing a discovery tool can return, because the
        # operator's next move is to conclude the table is not there.
        self._unreadable = []
        self._enumerated = 0
        try:
            raw_schemas = insp.get_schema_names() or []
        except Exception as exc:  # noqa: BLE001 - reported, never swallowed
            # A dialect with no schema concept raises or returns []; either way
            # the default namespace below is still tried, because "the schema
            # list is unreadable" and "there are no schemas" are different
            # facts and only one of them is normal.
            self._note_unreadable("schema_list", exc)
            raw_schemas = []
        named = [s for s in raw_schemas if s and not self._is_system_namespace(s)]
        schemas: list[str] = named or [""]

        out: list[SiloAsset] = []
        seen: set[tuple[str, str]] = set()
        for schema in schemas:
            for kind, getter in (("table", insp.get_table_names), ("view", insp.get_view_names)):
                try:
                    names = getter(schema=schema or None)
                except Exception as exc:
                    # A dialect that cannot reflect one namespace must not cost
                    # the operator the rest of the database — but it must cost
                    # them a line in the report, or the missing tables are
                    # indistinguishable from tables that were never there.
                    self._note_unreadable(f"{kind}_list", exc, schema=schema)
                    continue
                self._enumerated += 1
                for t in names:
                    if (schema, t) in seen:
                        continue
                    seen.add((schema, t))
                    try:
                        cols = insp.get_columns(t, schema=schema or None)
                    except Exception as exc:
                        self._note_unreadable("columns", exc, schema=schema, asset=t)
                        continue
                    col_names = tuple(c["name"] for c in cols)
                    pk, fks = self._declared_keys(
                        insp,
                        t,
                        schema or None,
                        note=lambda k, e, _s=schema, _t=t: self._note_unreadable(
                            k, e, schema=_s, asset=_t
                        ),
                    )
                    out.append(
                        SiloAsset(
                            silo=self._silo,
                            name=t,
                            kind=kind,
                            columns=col_names,
                            location=self._uri,
                            row_count=-1,
                            schema=schema,
                            primary_key=pk,
                            foreign_keys=fks,
                            # "keys_reflected" is the flag that makes an empty
                            # primary_key mean something: the source *was*
                            # asked. Without it, a CSV's empty key list and an
                            # unkeyed table's would be indistinguishable, and a
                            # consumer would report "no primary key declared"
                            # for a source that has no constraints to declare.
                            extras={"keys_reflected": True},
                        )
                    )

        # Counted only once the table count is known to be small enough for it
        # to be cheap, and never for a silo we have just decided is too big.
        #
        # ``SiloAsset`` is frozen, deliberately — an asset is a statement about
        # the source, and a mutable one invites a caller to "fix" it. So the
        # count is applied through ``replace`` rather than by assignment, which
        # is also why the count cannot be filled in lazily behind the caller's
        # back: it is either part of the value or it is absent.
        if len(out) > _ROW_COUNT_MAX_ASSETS:
            for asset in out:
                asset.extras["row_count_deferred"] = True
            return out
        counted = [
            replace(asset, row_count=self.count_rows(asset.name, schema=asset.schema))
            for asset in out
        ]
        # Stamped **after** the counts, because ``count_rows`` can itself fail
        # and that failure belongs in the same report. Every asset carries the
        # count and not the list: the list is one silo-level fact, and copying
        # it onto 3 000 assets is the payload regression ``/api/silos`` was
        # split to avoid. The full list travels on the silo record and on
        # :meth:`diagnostics`.
        for asset in counted:
            asset.extras["unreadable_count"] = len(self._unreadable)
        return counted

    def _note_unreadable(
        self,
        kind: str,
        exc: BaseException,
        *,
        schema: str = "",
        asset: str = "",
    ) -> None:
        """Record one thing the catalogue was asked for and did not return.

        ``kind`` names **what** failed — ``schema_list``, ``table_list``,
        ``view_list``, ``columns``, ``primary_key``, ``foreign_keys``,
        ``row_count`` — because "could not read the columns" and "could not read
        the table list" are different facts and an operator fixes them
        differently. The reason is the exception's type and the first 200
        characters of its message; the traceback is not copied here because a
        per-table entry repeated 3 000 times is a log, not a report.
        """
        self._unreadable.append(
            {
                "schema": schema,
                "asset": asset,
                "kind": kind,
                "reason": f"{type(exc).__name__}: {str(exc)[:200]}",
            }
        )

    def diagnostics(self) -> dict[str, Any]:
        """What :meth:`assets` could not read, and why its list may be short.

        The contract, stated so a caller can rely on it: an empty ``assets()``
        list is never ambiguous. Either ``unreadable`` is non-empty and says
        what failed, or ``enumerated`` is greater than zero — the database was
        asked for its tables and answered "none". ``enumerated == 0`` together
        with an empty ``unreadable`` is impossible, and a test pins that.

        Read after ``assets()``, not before: both counters describe that call.
        """
        return {
            "unreadable": [dict(u) for u in self._unreadable],
            "unreadable_count": len(self._unreadable),
            "enumerated": self._enumerated,
        }

    def count_rows(self, asset: str, *, schema: str = "", catalog: str = "") -> int:
        """``SELECT COUNT(*)`` for one asset, or ``-1`` when it cannot be read.

        The count that used to be taken for every table inside
        :meth:`assets` — now a thing a caller asks for by name, so a screen can
        fetch counts for the page it is showing instead of paying for the whole
        warehouse at registration time.

        A failure returns ``-1`` rather than raising: a table with an odd type or
        a revoked grant is a fact to report, not a reason to lose the metadata
        for every other table in the database.

        v0.8.64: an **empty table now counts as 0**, not as unknown. The
        expression inherited from ``assets()`` was ``int(... .scalar() or -1)``,
        which maps a legitimate ``0`` to ``-1`` because ``0`` is falsy — so
        every empty table in every run so far was reported as "row count
        unavailable". ``COUNT(*)`` always returns exactly one row, so ``None``
        from ``scalar()`` means the query did not run, and only that is unknown.
        """
        try:
            with self._engine.connect() as conn:
                target = self._qualify(conn.dialect.identifier_preparer, asset, schema)
                value = conn.execute(text(f"SELECT COUNT(*) FROM {target}")).scalar()
                return -1 if value is None else int(value)
        except Exception as exc:  # noqa: BLE001 - reported as -1 *and* recorded
            # ``-1`` already means "not reported", and it is still returned so a
            # single unreadable table cannot lose the rest of the database. The
            # report is what stops ``-1`` from being the only trace: a deferred
            # count is a policy (``row_count_deferred``) while this one is a
            # failure, and a consumer has to be able to tell them apart.
            self._note_unreadable("row_count", exc, schema=schema, asset=asset)
            return -1

    @staticmethod
    def _declared_keys(
        insp,
        table: str,
        schema: str | None,
        note: "Any | None" = None,
    ) -> tuple[tuple[str, ...], tuple[tuple[tuple[str, ...], str, str, tuple[str, ...]], ...]]:
        """The primary and foreign keys the source declares for one table.

        v0.8.64. ``fk_candidates.csv`` was derived entirely from *evidence* —
        profile similarity, bloom overlap — while the database next to the
        profiler had the constraints written down in its own catalogue. Reading
        them costs two reflection calls per table and turns a guess into a
        fact where the fact exists.

        Both calls are wrapped individually: a view has no constraints and some
        dialects raise rather than returning empty (SQLite's ``get_foreign_keys``
        needs the table to exist and is fine, but a dialect that cannot reflect
        constraints must not cost the operator the ``assets()`` call).

        The reference is kept as ``(columns, ref_schema, ref_table,
        ref_columns)`` and the referenced *silo* is deliberately **not**
        resolved here. A foreign key names a table in this database; whether that
        table belongs to this silo is a question only the project knows, and
        guessing it in the connector would put a cross-silo claim in a metadata
        field. ``ref_schema`` is what the source wrote, which may be empty.
        """
        primary: tuple[str, ...] = ()
        try:
            constraint = insp.get_pk_constraint(table, schema=schema) or {}
            names = constraint.get("constrained_columns") or []
            primary = tuple(str(c) for c in names)
        except Exception as exc:  # noqa: BLE001 - reported through ``note``
            primary = ()
            if note is not None:
                note("primary_key", exc)

        foreign: list[tuple[tuple[str, ...], str, str, tuple[str, ...]]] = []
        try:
            for fk in insp.get_foreign_keys(table, schema=schema) or []:
                local = tuple(str(c) for c in (fk.get("constrained_columns") or []))
                referred = tuple(str(c) for c in (fk.get("referred_columns") or []))
                if not local or not referred:
                    continue
                foreign.append(
                    (
                        local,
                        str(fk.get("referred_schema") or ""),
                        str(fk.get("referred_table") or ""),
                        referred,
                    )
                )
        except Exception as exc:  # noqa: BLE001 - reported through ``note``
            foreign = []
            if note is not None:
                note("foreign_keys", exc)
        return primary, tuple(foreign)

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