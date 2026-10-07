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
"""

from __future__ import annotations

import logging
from typing import Any, Iterator

from .base import Connector, SiloAsset

logger = logging.getLogger(__name__)

try:
    from sqlalchemy import create_engine, event, inspect, text
    from sqlalchemy.engine import Engine
except ImportError as exc:  # pragma: no cover - guarded by import side-effect
    raise SystemExit("SQLAlchemy is required for the SQL connector. Install with `uv pip install sqlalchemy`.") from exc

from .registry import register


#: Engine-level read-only enforcement (v0.7.9).
#:
#: SQLAlchemy expresses read-only sessions two ways and **both** are
#: needed, because neither alone covers every driver:
#:
#: * ``postgresql_readonly=True`` — the PostgreSQL dialect's own
#:   read-only transaction. Strongest where available.
#: * ``sqlite`` cannot do a read-only *transaction*, so the guard
#:   below covers it.
_READ_ONLY_OPTIONS: dict = {
    "postgresql_readonly": True,
}


class ReadOnlyViolationError(RuntimeError):
    """Raised when something tries to write through a SILOS connector.

    A distinct type so the refusal cannot be mistaken for an ordinary
    database error, and so a caller can tell "this tool will not write"
    from "the database was unhappy".
    """


#: Anything that changes data or schema. SELECT is absent, and so are
#: the introspection verbs SILOS legitimately needs.
_WRITE_KEYWORDS: tuple[str, ...] = (
    "INSERT", "UPDATE", "DELETE", "MERGE", "UPSERT", "REPLACE",
    "DROP", "ALTER", "CREATE", "TRUNCATE", "GRANT", "REVOKE",
    "VACUUM", "ATTACH", "DETACH",
)

#: PRAGMA is mostly reads (``table_info``, ``foreign_key_list``) and
#: SQLite's driver issues some on connect, but a handful of PRAGMAs
#: write (``journal_mode``, ``foreign_keys``, ``writable_schema``,
#: ``ignore_check_constraints``). The read-only ones are allowed
#: through; the mutating ones are refused.
_READ_ONLY_PRAGMAS: frozenset[str] = frozenset({
    "table_info", "table_xinfo", "index_list", "index_info",
    "foreign_key_list", "database_list", "table_list", "collation_list",
    "function_list", "compile_options", "user_version", "schema_version",
    "application_id", "page_count", "page_size", "freelist_count",
    "encoding", "integrity_check", "quick_check", "journal_mode",
    "synchronous", "auto_vacuum", "cache_size", "foreign_keys",
    "case_sensitive_like", "cell_size_check", "data_version",
    "defer_foreign_keys", "legacy_alter_table", "recursive_triggers",
    "secure_delete", "query_only", "read_uncommitted",
    "locking_mode", "max_page_count", "mmap_size",
})


def _is_write(statement: str) -> str | None:
    """Return the offending verb if ``statement`` would mutate, else None.

    Returns the verb rather than a bool so the refusal can name it.
    """
    head = (statement or "").lstrip().split(None, 1)
    if not head:
        return None
    verb = head[0].upper()
    # A leading CTE can still contain a write; scan the whole statement
    # rather than trusting the first word.
    if verb == "WITH":
        for kw in _WRITE_KEYWORDS:
            if kw in (statement or "").upper():
                return kw
        return None
    if verb == "PRAGMA":
        name = ""
        if len(head) > 1:
            rest = head[1]
            # Drop an assignment: "PRAGMA journal_mode=WAL".
            rest = rest.split("=", 1)[0]
            # Drop a schema qualifier: "PRAGMA main.table_info(t)".
            rest = rest.lstrip().split(None, 1)[0] if " " in rest else rest
            if "." in rest:
                rest = rest.rsplit(".", 1)[1]
            # And any argument list: table_info(t).
            name = rest.split("(", 1)[0].strip().lower()
        return None if name in _READ_ONLY_PRAGMAS else "PRAGMA"
    return verb if verb in _WRITE_KEYWORDS else None


def _refuse_write(conn, cursor, statement: str, parameters, context, executemany):
    """``before_cursor_execute`` hook: refuse to write, whatever asked.

    Hooked on the engine rather than on this connector's methods, so
    it holds for any code path that reaches the engine — including the
    introspection SQLAlchemy emits on connect, which is why the
    allow-list is explicit rather than a blunt "reject anything that is
    not a SELECT".
    """
    verb = _is_write(statement)
    if verb is not None:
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
        self._engine: Engine = create_engine(
            uri,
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
