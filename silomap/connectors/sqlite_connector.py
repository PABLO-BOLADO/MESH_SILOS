"""SQLite connector — read-only, multi-table, type-aware."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Iterator

from .base import Connector, ReadOnlyError, SiloAsset
from .registry import register


class SQLiteConnector:
    """Wraps a SQLite file in URI mode (``mode=ro``).

    The connector never executes an ``INSERT`` / ``UPDATE`` / ``DELETE``
    / ``CREATE``. If you need to write back, do it in your own tooling,
    not in silomap.
    """

    def __init__(self, uri: str, silo_name: str) -> None:
        path = self._path_from_uri(uri)
        if not Path(path).exists():
            raise FileNotFoundError(path)
        # file: SQLite path?mode=ro is the safest pragma; we open read-only.
        # ``check_same_thread=False`` is safe here because every cursor
        # call only reads; we never share the connection across threads
        # mutably. We use ``uri=True`` to honour the read-only mode flag.
        self._conn = sqlite3.connect(
            f"file:{path}?mode=ro",
            uri=True,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._silo = silo_name
        self._uri = uri

    @staticmethod
    def _path_from_uri(uri: str) -> str:
        # accept both sqlite:///abs/path and sqlite:relative/path
        if "://" in uri:
            return uri.split("://", 1)[1]
        if uri.startswith("sqlite:"):
            return uri[len("sqlite:"):]
        return uri

    def assets(self) -> list[SiloAsset]:
        cur = self._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        tables = [r[0] for r in cur.fetchall()]
        out: list[SiloAsset] = []
        for t in tables:
            cols = self._columns(t)
            count = self._count(t)
            out.append(SiloAsset(
                silo=self.silo_name,
                name=t,
                kind="table",
                columns=tuple(cols),
                location=self._uri,
                row_count=count,
            ))
        return out

    def iter_rows(self, asset: str) -> Iterator[dict[str, Any]]:
        # Sanity: refuse ``asset`` names that look like SQL injections.
        if not asset.replace("_", "").isalnum():
            raise ValueError(f"Refusing asset name {asset!r}; must be alphanumeric/_")
        cur = self._conn.execute(f'SELECT * FROM "{asset}"')
        cols = [d[0] for d in cur.description]
        for row in cur:
            yield dict(zip(cols, row))

    def values(self, asset: str, column: str) -> Iterator[Any]:
        if not asset.replace("_", "").isalnum():
            raise ValueError(f"Refusing asset name {asset!r}; must be alphanumeric/_")
        if not column.replace("_", "").isalnum():
            raise ValueError(f"Refusing column name {column!r}; must be alphanumeric/_")
        cur = self._conn.execute(f'SELECT "{column}" FROM "{asset}"')
        for (val,) in cur:
            yield val

    def close(self) -> None:
        self._conn.close()

    @property
    def silo_name(self) -> str:
        return self._silo

    # ---- internals ------------------------------------------------------

    def _columns(self, table: str) -> list[str]:
        cur = self._conn.execute(f'PRAGMA table_info("{table}")')
        return [r[1] for r in cur.fetchall()]

    def _count(self, table: str) -> int:
        try:
            cur = self._conn.execute(f'SELECT COUNT(*) FROM "{table}"')
            return int(cur.fetchone()[0])
        except sqlite3.DatabaseError:
            return -1


def _factory(uri: str, name: str) -> Connector:
    return SQLiteConnector(uri, name)


register("sqlite", _factory)