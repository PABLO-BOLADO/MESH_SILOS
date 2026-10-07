"""SQLAlchemy-based connector — read-only, multi-table, multi-dialect.

Works with Postgres, MySQL, SQL Server, Oracle, SQLite (via URI).
The DSN is supplied as a SQLAlchemy URL (``postgresql+psycopg://...``,
``mysql+pymysql://...`` etc.); for air-gapped environments we also
accept a ``mssql+pyodbc://...?driver=...`` form.

Streaming is supported via ``iter_rows(chunk_size=...)`` and the
``values`` generator paginates server-side with ``LIMIT/OFFSET`` or
``KEYSET`` cursors when the dialect supports it.

Requires the optional dependency ``sqlalchemy`` (>= 1.4). The
connector is *not* imported at package load time; it registers itself
on import. Callers that don't need it pay no cost.

Read-only is enforced twice, because either mechanism alone has a gap.

* **The driver.** ``postgresql_readonly=True`` for PostgreSQL, and
  ``mode=ro`` forced onto SQLite URLs, so SQLite refuses the write
  itself rather than a Python hook.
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


def _force_readonly_sqlite(uri: str) -> str:
    """Open a SQLite URL ``mode=ro`` at the driver level.

    ``sqlite:///path`` is read-write as far as SQLite is concerned, so
    the engine-level hook was the only thing refusing a write there;
    adding ``mode=ro`` makes SQLite refuse it first, which is what
    "enforced by the driver" has to mean.

    The database part must become a ``file:`` URI: SQLAlchemy hands it
    to ``sqlite3.connect`` verbatim and only honours the query when
    ``uri=true`` is present, so ``sqlite:///path?mode=ro`` silently
    warns and stays writable (measured). Hence the URL API rather than
    string surgery — the leading slash of ``sqlite:///`` is easy to
    mangle. Left alone: a URL that already carries a ``mode`` (the
    operator's choice wins) and in-memory databases, which have no
    file to protect.
    """
    try:
        url = make_url(uri)
    except Exception:  # pragma: no cover - let create_engine report it
        return uri
    if url.get_backend_name() != "sqlite" or "mode" in url.query:
        return uri
    database = url.database or ""
    if not database or ":memory:" in database:
        return uri
    if not database.startswith("file:"):
        url = url.set(database=f"file:{database}")
    return url.update_query_dict({"mode": "ro", "uri": "true"}).render_as_string(
        hide_password=False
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
            f"SILOS is read-only by contract and refused to execute "
            f"{verb!r}. A data-governance run must never mutate the "
            f"silos it reads; connect with a read-only database role "
            f"as a second layer."
        )
    return None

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
        # for them the hook is the *only* layer: ``sqlite:///path`` is
        # a read-write database as far as SQLite is concerned, and a
        # text classifier is a heuristic while the driver is a fact.
        self._engine: Engine = create_engine(
            _force_readonly_sqlite(uri),
            future=True,
            echo=False,
            execution_options=_READ_ONLY_OPTIONS,
        )
        event.listen(self._engine, "before_cursor_execute", _refuse_write)

        self._silo = silo_name
        self._uri = uri

    def assets(self) -> list[SiloAsset]:
        # v0.6.1 bug fix: this used ``self._engine.dialect.inspector``,
        # which does not exist on a SQLAlchemy 2.x dialect, and passed
        # the Connection *positionally* to ``get_table_names`` — whose
        # first positional parameter is ``schema``, not a bind. The
        # result was an ``AttributeError`` on every database, so
        # ``assets()`` had never worked: the quote guard below was
        # unreachable code. Reflect through the engine-level inspector.
        insp = inspect(self._engine)
        tables = insp.get_table_names()
        out: list[SiloAsset] = []
        for t in tables:
            with self._engine.connect() as conn:
                cols = insp.get_columns(t)
                col_names = tuple(c["name"] for c in cols)
                # v0.6.1 security: the table name comes from a remote
                # database we do not control, so it is untrusted input.
                # SQLAlchemy's text() binds values, not identifiers, so
                # the name still has to be validated before it is
                # interpolated. A name with a quote broke the query and
                # lost the whole silo.
                count = -1
                if _is_safe_ident(t):
                    try:
                        count = int(
                            conn.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar()
                            or -1
                        )
                    except Exception:
                        count = -1
                else:
                    logger.warning(
                        "silos sqlalchemy: table %r skipped — identifier "
                        "contains characters outside [A-Za-z0-9_] and the "
                        "row count cannot be safely quoted", t,
                    )
            out.append(
                SiloAsset(
                    silo=self._silo,
                    name=t,
                    kind="table",
                    columns=col_names,
                    location=self._uri,
                    row_count=count,
                )
            )
        return out

    def iter_rows(self, asset: str, *, chunk_size: int = 10_000) -> Iterator[dict[str, Any]]:
        if not _is_safe_ident(asset):
            raise ValueError(f"Refusing asset name {asset!r}")
        with self._engine.connect() as conn:
            result = conn.execution_options(stream_results=True).execute(text(f'SELECT * FROM "{asset}"'))
            while True:
                rows = result.fetchmany(chunk_size)
                if not rows:
                    break
                keys = result.keys()
                for row in rows:
                    yield dict(zip(keys, row))

    def values(self, asset: str, column: str, *, chunk_size: int = 10_000) -> Iterator[Any]:
        if not _is_safe_ident(asset) or not _is_safe_ident(column):
            raise ValueError(f"Refusing name(s) {asset!r} {column!r}")
        with self._engine.connect() as conn:
            result = conn.execution_options(stream_results=True).execute(text(f'SELECT "{column}" FROM "{asset}"'))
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


def _is_safe_ident(name: str) -> bool:
    return bool(name) and name.replace("_", "").isalnum()


def _factory(uri: str, name: str) -> Connector:
    return SQLAlchemyConnector(uri, name)


register("sqlalchemy", _factory)
register("sqlalchemy+postgresql", _factory)
register("sqlalchemy+mysql", _factory)
register("sqlalchemy+mssql", _factory)
register("sqlalchemy+oracle", _factory)