"""SQLite connector — read-only, multi-table, type-aware."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from ..fabric.identifiers import quote_identifier
from .base import Connector, ConnectorSourceError, SiloAsset
from .registry import register
from .resilience import validate_columns, with_retry, with_timeout

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _TableSchema:
    """The two per-*table* facts the read path needs, read once.

    Both used to be re-read per *column*. Measured on a warehouse fixture
    (2 SQLite silos, 3 000 tables, 24 000 columns): 102 002 SQL statements
    spent in profiling alone, i.e. **4.25 per column where the data needs
    one** — a `PRAGMA table_info` in :meth:`SQLiteConnector.values` for a
    per-table fact, plus `_natural_order` re-reading `sqlite_master` *and*
    `PRAGMA table_info` on every call.

    Cached for the lifetime of the connection, which is safe because the
    connector is read-only: `mode=ro`, `PRAGMA query_only=1` and a
    default-deny authorizer between them mean nothing this object does can
    change a schema underneath the entry.
    """

    #: Column names in ``PRAGMA table_info`` order.
    columns: tuple[str, ...]
    #: ``" ORDER BY rowid"`` or ``""``. See :meth:`SQLiteConnector._natural_order`.
    natural_order: str


class SQLiteConnector:
    """Wraps a SQLite file in URI mode (``mode=ro``).

    The connector never executes an ``INSERT`` / ``UPDATE`` / ``DELETE``
    / ``CREATE``. If you need to write back, do it in your own tooling,
    not in silos. ``mode=ro`` covers the *main* database only —
    ``ATTACH`` on the same handle writes a second one, hence the
    guarded :class:`_ReadOnlyConnection`.

    Reads are wrapped in :func:`with_retry` and :func:`with_timeout`
    so a corrupt page / disk hiccup doesn't kill a 1 M-row weave:
      * ``$MESH_CONNECTOR_RETRIES`` (default 3) — attempts.
      * ``$MESH_CONNECTOR_TIMEOUT`` (default 60 s) — wall budget per
        asset probe.
    """

    def __init__(self, uri: str, silo_name: str) -> None:
        path = self._path_from_uri(uri)
        if not Path(path).exists():
            raise FileNotFoundError(path)
        # ``factory`` makes the handle itself refuse to write.
        self._conn = sqlite3.connect(
            f"file:{path}?mode=ro",
            uri=True,
            check_same_thread=False,
            factory=_ReadOnlyConnection,
        )
        self._conn.row_factory = sqlite3.Row
        # Layer 3, applied via the base class so the guard need not exempt itself.
        sqlite3.Connection.execute(self._conn, "PRAGMA query_only=1")
        # Layer 4: default-deny authorizer. Measured blind spot — an ATTACH
        # of ':memory:' fires no callback — so this never carries alone.
        self._conn.set_authorizer(_read_authorizer)
        # v0.6.0: sqlite3 connections are NOT safe for concurrent use
        # even with check_same_thread=False. Two threads calling
        # ``conn.execute()`` at the same time can interleave cursor
        # state and make a PRAGMA table_info return an empty result —
        # which surfaced as a bogus "missing column" SchemaError.
        # We serialise every statement behind this lock.
        self._lock = threading.Lock()
        #: Per-table schema facts, read once and reused for every column.
        #: Keyed by asset name. Populated by :meth:`_schema`, which
        #: :meth:`values` and :meth:`_probe_table` both go through.
        self._schema_cache: dict[str, _TableSchema] = {}
        self._silo = silo_name
        self._uri = uri
        self._max_attempts = int(os.environ.get("MESH_CONNECTOR_RETRIES", "3"))
        self._timeout_s = float(os.environ.get("MESH_CONNECTOR_TIMEOUT", "60"))

    @staticmethod
    def _path_from_uri(uri: str) -> str:
        # accept both sqlite:///abs/path and sqlite:relative/path
        if "://" in uri:
            return uri.split("://", 1)[1]
        if uri.startswith("sqlite:"):
            return uri[len("sqlite:") :]
        return uri

    def assets(self) -> list[SiloAsset]:
        # v0.8.22: a file that is not a database raised
        # ``sqlite3.DatabaseError`` straight out of the connector -- a
        # driver type naming neither the silo nor the fact that this is a
        # *source* problem. Wrapped so a caller can tell "this file is
        # broken" from "the connector is broken", with the driver
        # exception preserved as __cause__.
        try:
            with self._lock:
                cur = self._conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
                tables = [r[0] for r in cur.fetchall()]
        except sqlite3.DatabaseError as exc:
            raise ConnectorSourceError(
                f"sqlite silo {self.silo_name!r} ({self._uri!r}) is not a readable "
                f"SQLite database: {exc}"
            ) from exc
        out: list[SiloAsset] = []
        for t in tables:
            # v0.8.40: a table whose name carries a space, an accent or a
            # quote is no longer a reason to skip it. The name is quoted
            # (see :func:`quote_identifier`) so it stays one inert
            # identifier. The except below now catches only the names no
            # quoting can express (empty / NUL / over-length) and a probe
            # that genuinely failed.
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
                "sqlite silo %r: all %d table(s) were unreadable; the silo "
                "will register no assets",
                self.silo_name, len(tables),
            )
        return out

    def iter_rows(
        self, asset: str, *, schema: str = "", catalog: str = ""
    ) -> Iterator[dict[str, Any]]:
        # ``schema``/``catalog`` are accepted for protocol parity and ignored:
        # SQLite addresses tables by bare name (the ``main`` database).
        # The name comes from the third-party file, not the caller, so it
        # is quoted rather than trusted: a hostile name becomes one inert
        # identifier instead of reaching the SQL text raw.
        quoted = quote_identifier(asset, kind="asset")
        with self._lock:
            cur = self._conn.execute(f"SELECT * FROM {quoted}")
            cols = [d[0] for d in cur.description]
            rows = cur.fetchall()
        for row in rows:
            yield dict(zip(cols, row))

    def values(
        self,
        asset: str,
        column: str,
        *,
        schema: str = "",
        catalog: str = "",
        limit: int | None = None,
    ) -> Iterator[Any]:
        quoted_asset = quote_identifier(asset, kind="asset")
        quoted_column = quote_identifier(column, kind="column")
        # v0.6.0: fetch the whole column in ONE locked transaction.
        # Streaming row-by-row while holding the lock would serialise
        # every other thread for the entire scan; one fetchall() keeps
        # the critical section short. Profiler only ever samples the
        # first ``max_rows_per_column`` values anyway.
        #
        # U-03: ``limit`` is pushed into the SQL, so a 50M-row table is read
        # as the 10 000 rows the profiler will actually use rather than
        # streamed and abandoned. SQLite takes a trailing ``LIMIT n`` and the
        # value is coerced with ``int()``, so it cannot reach the text as
        # anything but a number.
        limit_sql = f" LIMIT {int(limit)}" if limit is not None else ""
        with self._lock:
            # Schema check against the cached columns — this used to be its own
            # ``PRAGMA table_info`` on every call, which is a per-table fact.
            schema = self._schema(asset)
            validate_columns(asset, list(schema.columns), [column])
            cur = self._conn.execute(
                f"SELECT {quoted_column} FROM {quoted_asset}"
                + schema.natural_order
                + limit_sql
            )
            values = cur.fetchall()
        for (val,) in values:
            yield val

    def _schema(self, asset: str) -> _TableSchema:
        """Columns and natural-order clause for ``asset``, read at most once.

        **Must be called with** ``self._lock`` **held** — it runs SQL on the
        shared handle, which is not safe for concurrent use even with
        ``check_same_thread=False`` (see :meth:`__init__`).

        The point of this method is the *count* of statements, not their cost:
        a warehouse weave issued 4.25 statements per column where the data
        needs one, and two of the spare three were the same per-table facts
        re-read per column. ``tools/_measure_weave_budget.py --statements``
        gates on that number.
        """
        cached = self._schema_cache.get(asset)
        if cached is not None:
            return cached
        quoted = quote_identifier(asset, kind="asset")
        columns = tuple(r[1] for r in self._conn.execute(f"PRAGMA table_info({quoted})"))
        schema = _TableSchema(
            columns=columns,
            natural_order=self._natural_order(asset, columns),
        )
        self._schema_cache[asset] = schema
        return schema

    def _natural_order(self, asset: str, columns: tuple[str, ...]) -> str:
        """``ORDER BY rowid`` when the table has one, else nothing.

        v0.8.23: ``iter_rows()`` does ``SELECT *``, which is a table scan
        and therefore rowid order. ``values()`` projected a single
        column, and SQLite answers that from a covering index when one
        exists -- so on a table with a PRIMARY KEY the same row came back
        in two different orders depending on which method was called.

        Measured on four rows inserted zeta, alpha, mu, beta:

            iter_rows()  -> zeta, alpha, mu, beta   (table scan)
            values()     -> alpha, beta, mu, zeta   (index order)

        A caller zipping the two got silently misaligned data, which is
        worse than either order on its own. Neither order is more
        correct, but they have to agree, and ``iter_rows`` is the
        reference because it is what every other read path does.

        ``WITHOUT ROWID`` tables have no rowid; there the table *is* the
        primary-key index, so a full scan and an index scan already agree
        and the clause would be a syntax error.

        v0.8.27: a bare ``rowid`` is an **alias only when no column of
        that name exists**. SQLite gives the column precedence, so a table
        with a ``rowid`` column sorted by that column's *value* while
        ``iter_rows()`` returned rowid order -- the exact disagreement
        this was written to remove, surviving the first attempt.

        A column of that name also makes ``oid`` and ``_rowid_``
        unusable, since all three resolve to the column. There is no way
        to name the rowid on such a table, so the clause is omitted and
        the divergence is logged rather than shipped silently.

        ``columns`` is passed in rather than re-read: the caller has already
        asked SQLite for them, and asking again was one of the three redundant
        statements per column. The dependency is real and is why this is a
        method on the connector rather than a free function — the clause
        depends on the *table's* DDL and column names, not on the column being
        read.
        """
        try:
            row = self._conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (asset,)
            ).fetchone()
        except sqlite3.DatabaseError:  # pragma: no cover - defensive
            return ""
        ddl = (row[0] or "") if row else ""
        if "WITHOUT ROWID" in ddl.upper():
            return ""
        if {c.lower() for c in columns} & {"rowid", "oid", "_rowid_"}:
            logger.warning(
                "sqlite silo %r, table %r: has a column named rowid/oid/_rowid_, "
                "so the rowid cannot be addressed by name. values() and "
                "iter_rows() may disagree on row order for this table.",
                self.silo_name, asset,
            )
            return ""
        return " ORDER BY rowid"

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @property
    def silo_name(self) -> str:
        return self._silo

    # ---- internals ------------------------------------------------------

    @staticmethod
    def _quoted(kind: str, name: str) -> str:
        """Quote an untrusted identifier as a single safe SQL token.

        Replaces the v0.6.1 reject-list. That policy refused any name
        outside ``[A-Za-z0-9_]`` on the premise that a legitimate business
        table never needs a space or punctuation. Measured against a real
        public schema (Northwind) the premise is false — its table
        ``Order Details`` has a space — and the effect was the one the old
        docstring said must not happen: a connected table was *skipped*,
        with only a log line, so data vanished from the weave silently.

        Quoting is what the SQL standard provides for exactly this. The
        canonical helper lives in :mod:`mesh_silos.fabric.identifiers`
        (the route exporters already use it for the same reason); reusing
        it keeps one definition of "safe identifier" in the tree. Only a
        name no quoting can express (empty, whitespace-only, a NUL byte,
        over the dialect length) still raises — as
        :class:`~mesh_silos.fabric.identifiers.UnsafeIdentifierError`, a
        ``ValueError``, so the ``assets()`` skip-and-log path still holds
        for a table whose name is genuinely unrepresentable.
        """
        return quote_identifier(name, kind=kind)

    def _probe_table(self, table: str) -> tuple[list[str], int]:
        """Read columns + row count with retry + timeout."""

        def _do() -> tuple[list[str], int]:
            with self._lock:
                # Columns come from the same cache `values()` uses, so a table
                # is described once per connection rather than once per reader.
                columns = self._schema(table).columns
                count = self._count(table)
            return list(columns), count

        return with_retry(
            lambda: with_timeout(_do, seconds=self._timeout_s, label=f"sqlite:{table}"),
            max_attempts=self._max_attempts,
            retry_on=(sqlite3.DatabaseError, OSError),
        )

    def _count(self, table: str) -> int:
        try:
            cur = self._conn.execute(f"SELECT COUNT(*) FROM {self._quoted('table', table)}")
            return int(cur.fetchone()[0])
        except sqlite3.DatabaseError:
            return -1


# ---------------------------------------------------------------------------
# Read-only enforcement, shared with the SQL connectors.
#
# This lives here, not in ``sqlalchemy_connector``, because the SQLite
# handle needs the same classifier and that module raises SystemExit on
# import when SQLAlchemy is absent. ``sqlalchemy_connector`` imports
# these names from here, so there is exactly one copy of the control.
# ---------------------------------------------------------------------------


class ReadOnlyViolationError(RuntimeError):
    """Raised when something tries to write through a MESH_SILOS connector.

    A distinct type so the refusal cannot be mistaken for an ordinary
    database error, and so a caller can tell "this tool will not write"
    from "the database was unhappy".
    """


#: Anything that changes data or schema. SELECT is absent, and so are
#: the introspection verbs MESH_SILOS legitimately needs.
#:
#: v0.8.27: ``ANALYZE`` and ``REINDEX`` were missing. Both *write*: ANALYZE
#: creates ``sqlite_stat1`` and REINDEX rebuilds indexes, and a security
#: pass measured ANALYZE changing the silo file's sha256 once the handle
#: came back read-write. Alone the statement guard is enough, but a
#: read-only classification that omits two writing verbs is one refactor
#: away from a write.
_WRITE_KEYWORDS: tuple[str, ...] = (
    "INSERT", "UPDATE", "DELETE", "MERGE", "UPSERT", "REPLACE",
    "DROP", "ALTER", "CREATE", "TRUNCATE", "GRANT", "REVOKE",
    "VACUUM", "ATTACH", "DETACH",
    "ANALYZE", "REINDEX",
)

#: PRAGMAs that may be issued, because a bare query of them returns
#: information about the database and writes nothing.
#:
#: Every entry is introspection-only. The previous list also carried
#: connection *settings* (``cache_size``, ``mmap_size``,
#: ``synchronous``, ``foreign_keys``, ``query_only``, ...) which are not
#: introspection at all: permitting a caller to issue them means
#: permitting a caller to change how MESH_SILOS' own handle behaves.
#:
#: ``journal_mode``, ``user_version``, ``application_id`` and
#: ``schema_version`` are header fields with both a read form and a
#: write form. They stay here **for the read form only**; the write
#: form is refused by :func:`_segment_verdict` on sight of the ``=``,
#: without consulting this set at all.
_READ_ONLY_PRAGMAS: frozenset[str] = frozenset({
    "table_info", "table_xinfo", "index_list", "index_info",
    "foreign_key_list", "database_list", "table_list", "collation_list",
    "function_list", "compile_options", "page_count", "freelist_count",
    "encoding", "integrity_check", "quick_check", "data_version",
    "journal_mode", "user_version", "application_id", "schema_version",
})

#: PRAGMAs SQLite can persist into the database file. Kept as an
#: explicit, testable inventory rather than a comment, because the
#: original defect was exactly a name-only allow-list that silently
#: included two of these: ``PRAGMA journal_mode=WAL`` and
#: ``PRAGMA user_version=42`` both rewrote the customer's silo header
#: and were observable as a sha256 change.
_WRITE_CAPABLE_PRAGMAS: frozenset[str] = frozenset({
    "journal_mode", "user_version", "application_id", "schema_version",
    "auto_vacuum", "page_size", "max_page_count", "secure_delete",
    "locking_mode", "writable_schema",
})


def _segments(sql: str) -> list[str]:
    """Split a statement on top-level ``;``, dropping comments and literals.

    Three things this buys, each of which was a bypass before:

    * **Comments.** ``/*x*/INSERT`` and ``--\\nUPDATE`` put something
      other than the verb first, so a ``statement.split()[0]`` check
      classified them as reads.
    * **Every statement.** ``SeLeCt 1; DROP TABLE t`` put the write in
      the second statement, where only the first was ever looked at.
    * **Literals are discarded, not preserved.** A legitimate read such
      as ``SELECT 'DROP TABLE t'`` must not be refused on the strength
      of text inside a quoted string — and a write can never hide
      inside one either.
    """
    out: list[str] = []
    cur: list[str] = []
    i, n, quote = 0, len(sql), None
    while i < n:
        ch = sql[i]
        if quote is not None:
            if ch == quote:
                # A doubled quote is an escaped quote, not a close.
                if i + 1 < n and sql[i + 1] == quote:
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if ch == "[":
            close = sql.find("]", i + 1)
            i = n if close == -1 else close + 1
            continue
        # SQL line comments are ``--`` + whitespace, or ``#``.
        if sql.startswith("--", i) and (i + 2 >= n or sql[i + 2].isspace()):
            nl = sql.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue
        if ch == "#":
            nl = sql.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue
        if sql.startswith("/*", i):
            # SQLite does not nest block comments.
            close = sql.find("*/", i + 2)
            i = n if close == -1 else close + 2
            continue
        if ch == ";":
            out.append("".join(cur))
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    out.append("".join(cur))
    return out


def _segment_verdict(segment: str) -> str | None:
    """Return the offending verb if this statement would mutate, else None.

    Returns the verb rather than a bool so the refusal can name it.
    """
    head = segment.strip().split(None, 1)
    if not head:
        return None
    verb = head[0].upper()
    # A leading CTE can still contain a write; scan the whole statement
    # rather than trusting the first word.
    if verb == "WITH":
        for kw in _WRITE_KEYWORDS:
            if kw in segment.upper():
                return kw
        return None
    if verb == "PRAGMA":
        rest = head[1] if len(head) > 1 else ""
        # Drop any argument list: table_info(t) / integrity_check(10).
        head_arg = rest.split("(", 1)[0]
        # A PRAGMA that assigns is a write whatever its name. This is the
        # rule that the old name-only allow-list lacked: SQLite PRAGMAs
        # mostly have a read form and a write form, so a name cannot
        # decide safety.
        if "=" in head_arg:
            return "PRAGMA assignment"
        name = head_arg.strip().lower()
        # Drop a schema qualifier: main.table_info(t).
        if "." in name:
            name = name.rsplit(".", 1)[1]
        return None if name in _READ_ONLY_PRAGMAS else "PRAGMA"
    return verb if verb in _WRITE_KEYWORDS else None


def _is_write(statement: str) -> str | None:
    """Classify a whole statement, refusing if *any* part of it writes."""
    for segment in _segments(statement or ""):
        verdict = _segment_verdict(segment)
        if verdict is not None:
            return verdict
    return None


#: Action codes the read pipeline actually asks about, measured by
#: recording every authorizer callback while ``assets()``,
#: ``iter_rows()`` and ``values()`` run: SQLITE_PRAGMA (only
#: ``table_info``), SQLITE_READ, SQLITE_SELECT and SQLITE_FUNCTION.
#: The rest are read-introspection codes kept for forward
#: compatibility; anything not listed is denied.
_READ_AUTHORIZER_CODES: frozenset[int] = frozenset(
    code
    for code in (
        getattr(sqlite3, name, None)
        for name in (
            "SQLITE_SELECT", "SQLITE_SELECT_COLUMN", "SQLITE_READ",
            "SQLITE_READ_INDEX", "SQLITE_FUNCTION", "SQLITE_RECURSIVE",
            "SQLITE_INDEX_INFO", "SQLITE_INDEX_XINFO", "SQLITE_INDEX_NULL",
            "SQLITE_DATABASE_LIST", "SQLITE_TABLE_INFO", "SQLITE_COLUMN_INFO",
        )
    )
    if code is not None
)


def _read_authorizer(
    action: int, arg1: str | None, arg2: str | None, db_name: str | None, trigger: str | None
) -> int:
    """Default-deny authorizer: allow reads, refuse everything else."""
    if action == sqlite3.SQLITE_PRAGMA:
        return (
            sqlite3.SQLITE_OK
            if (arg1 or "").lower() in _READ_ONLY_PRAGMAS
            else sqlite3.SQLITE_DENY
        )
    return sqlite3.SQLITE_OK if action in _READ_AUTHORIZER_CODES else sqlite3.SQLITE_DENY


class _ReadOnlyCursor(sqlite3.Cursor):
    """Cursor that classifies before SQLite parses.

    Overriding ``Connection.execute`` alone would not be enough:
    ``conn.cursor()`` hands back a plain ``Cursor`` whose ``execute``
    bypasses the connection's override entirely.
    """

    def execute(self, sql, parameters=()):
        _guard(sql)
        return super().execute(sql, parameters)

    def executemany(self, sql, parameters):
        _guard(sql)
        return super().executemany(sql, parameters)

    def executescript(self, sql_script):
        _guard(sql_script)
        return super().executescript(sql_script)


class _ReadOnlyConnection(sqlite3.Connection):
    """Connection that refuses to write, whoever is holding it.

    This is deliberately a property of the *handle* and not of the
    call sites. Hiding ``_conn`` would make the escape awkward rather
    than impossible, and would also cost the operator a diagnostic tool
    they legitimately use; a connection that raises is both.
    """

    def execute(self, sql, parameters=()):
        _guard(sql)
        return super().execute(sql, parameters)

    def executemany(self, sql, parameters):
        _guard(sql)
        return super().executemany(sql, parameters)

    def executescript(self, sql_script):
        _guard(sql_script)
        return super().executescript(sql_script)

    def cursor(self, factory=None):
        if factory is None:
            factory = _ReadOnlyCursor
        return super().cursor(factory)


def _guard(sql: str) -> None:
    verb = _is_write(sql)
    if verb is not None:
        raise ReadOnlyViolationError(
            f"MESH_SILOS is read-only by contract and refused to execute "
            f"{verb!r}. A data-governance run must never mutate the "
            f"silos it reads; connect with a read-only database role "
            f"as a second layer."
        )


def _factory(uri: str, name: str) -> Connector:
    return SQLiteConnector(uri, name)


register("sqlite", _factory)