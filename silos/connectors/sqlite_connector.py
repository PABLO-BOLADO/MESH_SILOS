"""SQLite connector — read-only, multi-table, type-aware."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterator

from .base import Connector, SiloAsset
from .registry import register
from .resilience import validate_columns, with_retry, with_timeout

logger = logging.getLogger(__name__)


class SQLiteConnector:
    """Wraps a SQLite file in URI mode (``mode=ro``).

    The connector never executes an ``INSERT`` / ``UPDATE`` / ``DELETE``
    / ``CREATE``. If you need to write back, do it in your own tooling,
    not in silos.

    Reads are wrapped in :func:`with_retry` and :func:`with_timeout`
    so a corrupt page / disk hiccup doesn't kill a 1 M-row weave:
      * ``$SILOS_CONNECTOR_RETRIES`` (default 3) — attempts.
      * ``$SILOS_CONNECTOR_TIMEOUT`` (default 60 s) — wall budget per
        asset probe.
    """

    def __init__(self, uri: str, silo_name: str) -> None:
        path = self._path_from_uri(uri)
        if not Path(path).exists():
            raise FileNotFoundError(path)
        # ``check_same_thread=False`` is safe here because every cursor
        # call only reads; we never share the connection across threads
        # mutably. We use ``uri=True`` to honour the read-only mode flag.
        self._conn = sqlite3.connect(
            f"file:{path}?mode=ro",
            uri=True,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        # v0.6.0: sqlite3 connections are NOT safe for concurrent use
        # even with check_same_thread=False. Two threads calling
        # ``conn.execute()`` at the same time can interleave cursor
        # state and make a PRAGMA table_info return an empty result —
        # which surfaced as a bogus "missing column" SchemaError.
        # We serialise every statement behind this lock.
        self._lock = threading.Lock()
        self._silo = silo_name
        self._uri = uri
        self._max_attempts = int(os.environ.get("SILOS_CONNECTOR_RETRIES", "3"))
        self._timeout_s = float(os.environ.get("SILOS_CONNECTOR_TIMEOUT", "60"))

    @staticmethod
    def _path_from_uri(uri: str) -> str:
        # accept both sqlite:///abs/path and sqlite:relative/path
        if "://" in uri:
            return uri.split("://", 1)[1]
        if uri.startswith("sqlite:"):
            return uri[len("sqlite:") :]
        return uri

    def assets(self) -> list[SiloAsset]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
            tables = [r[0] for r in cur.fetchall()]
        out: list[SiloAsset] = []
        for t in tables:
            # v0.6.1: one unreadable table must not cost the operator the
            # whole silo. A hostile or simply awkward name is skipped
            # and logged; the safe tables around it still register.
            try:
                cols, count = self._probe_table(t)
            except ValueError as e:
                logger.warning(
                    "sqlite silo %r: skipping table %r — %s",
                    self.silo_name, t, e,
                )
                continue
            out.append(
                SiloAsset(
                    silo=self.silo_name,
                    name=t,
                    kind="table",
                    columns=tuple(cols),
                    location=self._uri,
                    row_count=count,
                )
            )
        if not out and tables:
            logger.warning(
                "sqlite silo %r: all %d table(s) were unreadable under the "
                "identifier policy (quotes/spaces in table names); the silo "
                "will register no assets",
                self.silo_name, len(tables),
            )
        return out

    def iter_rows(self, asset: str) -> Iterator[dict[str, Any]]:
        # Sanity: refuse ``asset`` names that look like SQL injections.
        self._validate_identifier("asset", asset)
        with self._lock:
            cur = self._conn.execute(f'SELECT * FROM "{asset}"')
            cols = [d[0] for d in cur.description]
            rows = cur.fetchall()
        for row in rows:
            yield dict(zip(cols, row))

    def values(self, asset: str, column: str) -> Iterator[Any]:
        self._validate_identifier("asset", asset)
        self._validate_identifier("column", column)
        # v0.6.0: fetch the whole column in ONE locked transaction.
        # Streaming row-by-row while holding the lock would serialise
        # every other thread for the entire scan; one fetchall() keeps
        # the critical section short. Profiler only ever samples the
        # first ``max_rows_per_column`` values anyway.
        with self._lock:
            # Schema check — at most one cheap PRAGMA query up front.
            cols = [r[1] for r in self._conn.execute(f'PRAGMA table_info("{asset}")')]
            validate_columns(asset, cols, [column])
            cur = self._conn.execute(f'SELECT "{column}" FROM "{asset}"')
            values = cur.fetchall()
        for (val,) in values:
            yield val

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @property
    def silo_name(self) -> str:
        return self._silo

    # ---- internals ------------------------------------------------------

    @staticmethod
    def _validate_identifier(kind: str, name: str) -> None:
        """Reject identifiers that are not plain alphanumeric/underscore.

        v0.6.1 — this is now applied to *table names discovered from the
        file*, not only to names the caller passes in. Table names come
        from ``sqlite_master``, i.e. from the third-party .sqlite file the
        user pointed SILOS at, which is untrusted input. Interpolating
        such a name into ``PRAGMA table_info("{table}")`` is a real
        injection: a table called ``inj"`` produced
        ``OperationalError: unrecognized token: "")"`` and aborted
        ``assets()`` for the whole silo.

        SQLite cannot bind identifiers as parameters, so the only safe
        options are to reject or to quote correctly. We reject: a
        legitimate business table essentially never needs a quote,
        space or punctuation in its name, and silently skipping such a
        table would hide data the operator believes they connected.
        """
        if not name.replace("_", "").isalnum():
            raise ValueError(
                f"Refusing {kind} name {name!r}; must be alphanumeric/_"
            )

    def _probe_table(self, table: str) -> tuple[list[str], int]:
        """Read columns + row count with retry + timeout."""
        # v0.6.1: validate the untrusted, file-derived table name BEFORE
        # it reaches any interpolated SQL statement.
        self._validate_identifier("table", table)

        def _do() -> tuple[list[str], int]:
            with self._lock:
                cols = [r[1] for r in self._conn.execute(f'PRAGMA table_info("{table}")')]
                count = self._count(table)
            return cols, count

        return with_retry(
            lambda: with_timeout(_do, seconds=self._timeout_s, label=f"sqlite:{table}"),
            max_attempts=self._max_attempts,
            retry_on=(sqlite3.DatabaseError, OSError),
        )

    def _count(self, table: str) -> int:
        try:
            cur = self._conn.execute(f'SELECT COUNT(*) FROM "{table}"')
            return int(cur.fetchone()[0])
        except sqlite3.DatabaseError:
            return -1


def _factory(uri: str, name: str) -> Connector:
    return SQLiteConnector(uri, name)


register("sqlite", _factory)
