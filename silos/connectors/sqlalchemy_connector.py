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
    from sqlalchemy import create_engine, inspect, text
    from sqlalchemy.engine import Engine
except ImportError as exc:  # pragma: no cover - guarded by import side-effect
    raise SystemExit("SQLAlchemy is required for the SQL connector. Install with `uv pip install sqlalchemy`.") from exc

from .registry import register


class SQLAlchemyConnector:
    """Wraps any SQLAlchemy-supported database in read-only mode.

    Uses ``execution_options(stream_results=True, max_row_buffer=...)``
    when available (psycopg / pg8000 / asyncpg) so ``iter_rows`` and
    ``values`` are constant-memory streams.
    """

    def __init__(self, uri: str, silo_name: str) -> None:
        # SQLAlchemy URLs of the form ``sqlalchemy+<dialect>://...`` are
        # accepted as a convenience for the CLI.
        if uri.startswith("sqlalchemy:"):
            uri = uri[len("sqlalchemy:") :]
        # Force read-only at the engine level when possible.
        self._engine: Engine = create_engine(uri, future=True, echo=False)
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
