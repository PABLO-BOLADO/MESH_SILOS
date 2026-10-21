"""DuckDB connector — native, read-only, schema-aware.

## Why this exists instead of ``sqlalchemy+duckdb``

DuckDB was already reachable through :mod:`mesh_silos.connectors.sqlalchemy_connector`,
and it did not work. Reproduced `[M]` against ``duckdb 1.5.6`` + ``duckdb-engine 0.17.0``:

* ``Inspector.get_schema_names()`` returns **qualified** names —
  ``['analitica.main', 'system.information_schema', 'system.main', 'temp.main']`` —
  while the connector held bare ones, so nothing was filtered;
* reflecting columns then raises inside the driver:
  ``_duckdb.BinderException: Referenced table "pg_catalog.pg_collation" not
  found!`` — the driver emits PostgreSQL's catalogue query against a DuckDB that
  no longer exposes that table;
* ``assets()`` caught it per table and returned **zero assets with no error**.

So the defect was never DuckDB: it is that ``duckdb-engine`` emulates PostgreSQL
and the emulation has drifted. DuckDB publishes its own catalogue —
``information_schema`` *and* ``duckdb_tables()`` — which is both more accurate and
one fewer dependency. This connector reads that catalogue directly.

## What it reads, and why each source

* **schemas** — ``information_schema.schemata``. It returns ``catalog_name`` and
  ``schema_name`` as **separate columns**, so excluding the engine's own
  namespaces is a comparison of two plain values rather than of a dotted string.
  That string is exactly what the SQLAlchemy path got wrong.
* **tables and views** — ``information_schema.tables``. One row per table with
  its ``table_type``, so both kinds come from the same query.
* **columns and types** — ``information_schema.columns``. The types are DuckDB's
  own names (``VARCHAR``, ``DOUBLE``, ``HUGEINT``), not a mapping.
* **primary keys** — ``table_constraints`` joined to ``key_column_usage``. The
  standard catalogue, so the join is the one every other database documents.
* **foreign keys** — ``referential_constraints`` joined to ``key_column_usage``
  and ``constraint_column_usage``. The parent table is only reachable through the
  referenced *unique* constraint: the child row names a constraint, not a table.
* **approximate size** — ``duckdb_tables()``. DuckDB keeps row-group counts, so
  this is free. The exact ``COUNT(*)`` is a separate call, deferred on a large
  silo by :data:`ROW_COUNT_MAX_ASSETS`.

Every query is per **namespace**, not per table: three queries plus two for keys,
whatever the table count. The SQLAlchemy path reflected per table, which on a
warehouse is the N+1 that ``_ROW_COUNT_MAX_ASSETS`` exists to soften.

## Identity, and the one rule that is a judgement call

``schema`` is part of an asset's identity (``SiloAsset.schema``), so
``analitica.contratos`` and ``staging.contratos`` are two tables, not one. The
**default** schema (``main``) is reported as ``""``, which is the same choice the
SQLAlchemy connector makes for SQLite: it keeps ids like ``duckdb_file.contratos``
stable and readable, and it cannot collide with a named schema because a named
schema always renders with its name.

## Read-only

``duckdb.connect(path, read_only=True)`` refuses every write at the engine, which
is stronger than a text classifier and needs no authorizer of our own. A
``:memory:`` database is refused outright: it would be a silo that exists only
inside this process, which is not a source.

## Honesty

``assets()`` never silently drops a table. Everything the catalogue was asked for
and did not return lands in :meth:`diagnostics` with the exception type and
message, following the contract the SQLAlchemy connector adopted in v0.8.68.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Iterator

from ..fabric.identifiers import quote_identifier
from .base import ConnectorSourceError, SiloAsset
from .registry import register

#: The schema every DuckDB file starts with. Reported as ``""`` in an asset's
#: identity — see the module docstring.
DEFAULT_SCHEMA = "main"

#: Namespaces DuckDB keeps for itself. Matched on the two *separate* columns the
#: catalogue returns, so ``analitica.main`` (a file's own schema) can never be
#: confused with ``system.main`` (the engine's).
SYSTEM_SCHEMAS: frozenset[str] = frozenset({"information_schema", "pg_catalog"})
SYSTEM_CATALOGS: frozenset[str] = frozenset({"system", "temp"})

#: Above this many assets the exact ``COUNT(*)`` per table is deferred and
#: ``row_count`` stays ``-1`` (the honest "not reported"), with
#: ``extras["row_count_deferred"]`` saying it was a policy. The same threshold
#: the SQLAlchemy connector uses, so the two behave alike on a warehouse.
ROW_COUNT_MAX_ASSETS = 200

_TABLES_SQL = """
SELECT table_catalog, table_schema, table_name, table_type
FROM information_schema.tables
ORDER BY table_catalog, table_schema, table_name
"""

_COLUMNS_SQL = """
SELECT table_catalog, table_schema, table_name, column_name, data_type, ordinal_position
FROM information_schema.columns
ORDER BY table_catalog, table_schema, table_name, ordinal_position
"""

_PRIMARY_KEYS_SQL = """
SELECT k.table_catalog, k.table_schema, k.table_name, k.column_name, k.ordinal_position
FROM information_schema.key_column_usage AS k
JOIN information_schema.table_constraints AS c
  ON c.constraint_catalog = k.constraint_catalog
 AND c.constraint_schema = k.constraint_schema
 AND c.constraint_name = k.constraint_name
WHERE c.constraint_type = 'PRIMARY KEY'
ORDER BY k.table_catalog, k.table_schema, k.table_name, k.ordinal_position
"""

#: The parent side is reachable only through ``referential_constraints``: the
#: child row names a constraint, and that constraint is the parent's *unique*
#: one. Verified against a real file `[M]` — the join returns
#: ``(polizas, dni) -> (clientes, dni)`` for a ``REFERENCES`` column.
_FOREIGN_KEYS_SQL = """
SELECT k.table_catalog, k.table_schema, k.table_name, k.column_name,
       ccu.table_schema, ccu.table_name, uk.column_name, k.ordinal_position
FROM information_schema.referential_constraints AS rc
JOIN information_schema.key_column_usage AS k
  ON k.constraint_catalog = rc.constraint_catalog
 AND k.constraint_schema = rc.constraint_schema
 AND k.constraint_name = rc.constraint_name
JOIN information_schema.constraint_column_usage AS ccu
  ON ccu.constraint_schema = rc.unique_constraint_schema
 AND ccu.constraint_name = rc.unique_constraint_name
JOIN information_schema.key_column_usage AS uk
  ON uk.constraint_schema = rc.unique_constraint_schema
 AND uk.constraint_name = rc.unique_constraint_name
 AND uk.ordinal_position = k.ordinal_position
ORDER BY k.table_catalog, k.table_schema, k.table_name, k.ordinal_position
"""

_ESTIMATED_ROWS_SQL = """
SELECT database_name, schema_name, table_name, estimated_size
FROM duckdb_tables()
"""


class DuckDBConnector:
    """A DuckDB file, opened read-only and reflected from its own catalogue."""

    def __init__(self, uri: str, silo_name: str) -> None:
        path = self._path_from_uri(uri)
        if not path or path == ":memory:":
            raise ConnectorSourceError(
                f"duckdb silo {silo_name!r} ({uri!r}) names no file: a DuckDB "
                "source must be a file on disk, not an in-process database"
            )
        if not Path(path).exists():
            raise FileNotFoundError(path)
        try:
            import duckdb
        except ImportError as exc:  # pragma: no cover - guarded by the extra
            raise SystemExit(
                "The `duckdb` package is required for a DuckDB silo. "
                'Install it with `uv pip install "mesh-silos[duckdb]"`.'
            ) from exc
        self._duckdb = duckdb
        try:
            # ``read_only`` is enforced by the engine, not by a heuristic over
            # the SQL text: every write attempt raises inside DuckDB.
            self._conn = duckdb.connect(path, read_only=True)
        except Exception as exc:  # noqa: BLE001 - named as a *source* problem
            raise ConnectorSourceError(
                f"duckdb silo {silo_name!r} ({uri!r}) could not be opened "
                f"read-only: {type(exc).__name__}: {exc}"
            ) from exc
        self._silo = silo_name
        self._uri = uri
        self._unreadable: list[dict[str, Any]] = []
        self._enumerated: int = 0

    @staticmethod
    def _path_from_uri(uri: str) -> str:
        """The file path behind ``duckdb:``, ``duckdb:///``, ``sqlalchemy+duckdb:///``.

        The prefixes are stripped longest-first so ``sqlalchemy+duckdb://`` cannot
        be mistaken for ``duckdb://``, and a Windows drive letter survives
        ``duckdb:///C:/…`` (which has three slashes but no path segment to drop).
        """
        rest = uri
        for prefix in (
            "sqlalchemy+duckdb://",
            "sqlalchemy+duckdb:",
            "duckdb://",
            "duckdb:",
        ):
            if rest.startswith(prefix):
                rest = rest[len(prefix) :]
                break
        while rest.startswith("//"):
            rest = rest[1:]
        if len(rest) > 2 and rest[0] == "/" and rest[2] == ":":
            rest = rest[1:]
        return rest

    @classmethod
    def is_system_namespace(cls, catalog: str, schema: str) -> bool:
        """Whether this ``(catalog, schema)`` pair is the engine's own bookkeeping.

        The two halves arrive **separately** from ``information_schema.schemata``,
        so there is no dotted string to parse and no ambiguity to get wrong:
        ``system.main`` and a file's own ``analitica.main`` are different pairs,
        and only the first is excluded. That is the distinction the SQLAlchemy
        connector has to reconstruct from a dotted name (``_is_system_namespace``
        there), which is where it used to fail.
        """
        return catalog.lower() in SYSTEM_CATALOGS or schema.lower() in SYSTEM_SCHEMAS

    # -- diagnostics -------------------------------------------------------

    def _note_unreadable(
        self,
        kind: str,
        exc: BaseException,
        *,
        schema: str = "",
        asset: str = "",
    ) -> None:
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

        Same contract as the SQLAlchemy connector's: an empty ``assets()`` is
        never ambiguous — either ``unreadable`` says what failed, or
        ``enumerated`` proves the catalogue was read and answered "no tables".
        """
        return {
            "unreadable": [dict(u) for u in self._unreadable],
            "unreadable_count": len(self._unreadable),
            "enumerated": self._enumerated,
        }

    # -- assets ------------------------------------------------------------

    def _rows(self, sql: str, kind: str) -> list[tuple]:
        """Run one catalogue query, reporting a failure instead of raising.

        A catalogue query that fails means the *whole* namespace could not be
        described, which is exactly the case that must not look like an empty
        database. It returns ``[]`` so the caller keeps going with whatever else
        it could read.
        """
        try:
            return self._conn.execute(sql).fetchall()
        except Exception as exc:  # noqa: BLE001 - reported through diagnostics
            self._note_unreadable(kind, exc)
            return []

    def assets(self) -> list[SiloAsset]:
        self._unreadable = []
        self._enumerated = 0

        columns: dict[tuple[str, str, str], list[tuple[str, str]]] = {}
        for cat, sch, tbl, col, dtype, _pos in self._rows(_COLUMNS_SQL, "columns"):
            columns.setdefault((cat, sch, tbl), []).append((col, dtype))

        primary: dict[tuple[str, str, str], list[str]] = {}
        for cat, sch, tbl, col, _pos in self._rows(_PRIMARY_KEYS_SQL, "primary_key"):
            primary.setdefault((cat, sch, tbl), []).append(col)

        foreign: dict[tuple[str, str, str], list[tuple]] = {}
        for cat, sch, tbl, col, ref_sch, ref_tbl, ref_col, _pos in self._rows(
            _FOREIGN_KEYS_SQL, "foreign_keys"
        ):
            foreign.setdefault((cat, sch, tbl), []).append((col, ref_sch, ref_tbl, ref_col))

        # ``estimated_size`` is decoration (DuckDB's row-group estimate); the
        # exact count is taken below, and only when it is cheap to take.
        estimated = {
            (db, sch, tbl): size
            for db, sch, tbl, size in self._rows(_ESTIMATED_ROWS_SQL, "estimated_rows")
        }

        out: list[SiloAsset] = []
        for cat, sch, tbl, table_type in self._rows(_TABLES_SQL, "table_list"):
            if self.is_system_namespace(cat, sch):
                continue
            self._enumerated += 1
            cols = columns.get((cat, sch, tbl))
            if not cols:
                # Asking columns separately from tables is deliberate: a table
                # whose columns cannot be read is a *reported* gap, while a
                # table that was never listed is invisible. The two must not be
                # the same outcome.
                self._note_unreadable(
                    "columns",
                    _NoColumns(f"no column rows for {sch}.{tbl}"),
                    schema=sch,
                    asset=tbl,
                )
                continue
            out.append(
                SiloAsset(
                    silo=self._silo,
                    name=tbl,
                    kind="view" if str(table_type).upper() == "VIEW" else "table",
                    columns=tuple(c for c, _t in cols),
                    location=self._uri,
                    row_count=-1,
                    schema="" if sch == DEFAULT_SCHEMA else sch,
                    primary_key=tuple(primary.get((cat, sch, tbl), [])),
                    foreign_keys=tuple(
                        ((col,), str(ref_sch), str(ref_tbl), (str(ref_col),))
                        for col, ref_sch, ref_tbl, ref_col in foreign.get((cat, sch, tbl), [])
                    ),
                    extras={
                        "keys_reflected": True,
                        "column_types": {c: t for c, t in cols},
                        "estimated_rows": int(estimated.get((cat, sch, tbl), -1)),
                    },
                )
            )

        if len(out) > ROW_COUNT_MAX_ASSETS:
            for asset in out:
                asset.extras["row_count_deferred"] = True
            return self._stamped(out)

        counted = [
            replace(asset, row_count=self.count_rows(asset.name, schema=asset.schema))
            for asset in out
        ]
        return self._stamped(counted)

    def _stamped(self, assets: list[SiloAsset]) -> list[SiloAsset]:
        for asset in assets:
            asset.extras["unreadable_count"] = len(self._unreadable)
        return assets

    def count_rows(self, asset: str, *, schema: str = "", catalog: str = "") -> int:
        """``SELECT COUNT(*)`` for one asset, or ``-1`` when it cannot be read."""
        target = self._qualify(asset, schema)
        try:
            value = self._conn.execute(f"SELECT COUNT(*) FROM {target}").fetchone()
            return -1 if value is None else int(value[0])
        except Exception as exc:  # noqa: BLE001 - reported as -1 *and* recorded
            self._note_unreadable("row_count", exc, schema=schema, asset=asset)
            return -1

    @staticmethod
    def _qualify(asset: str, schema: str = "") -> str:
        parts = [p for p in (DEFAULT_SCHEMA if not schema else schema, asset) if p]
        return ".".join(quote_identifier(p, kind="asset") for p in parts)

    # -- reads -------------------------------------------------------------

    def iter_rows(
        self, asset: str, *, schema: str = "", catalog: str = "", chunk_size: int = 10_000
    ) -> Iterator[dict[str, Any]]:
        target = self._qualify(asset, schema)
        cursor = self._conn.execute(f"SELECT * FROM {target}")
        cols = [d[0] for d in cursor.description]
        while True:
            rows = cursor.fetchmany(chunk_size)
            if not rows:
                break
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
        target = self._qualify(asset, schema)
        quoted_column = quote_identifier(column, kind="column")
        # ``limit`` is pushed into the SQL so a wide table is read as the rows
        # the profiler will use rather than streamed and abandoned. Coerced with
        # ``int()``, so it cannot reach the text as anything but a number.
        limit_sql = f" LIMIT {int(limit)}" if limit is not None else ""
        cursor = self._conn.execute(f"SELECT {quoted_column} FROM {target}{limit_sql}")
        for (value,) in cursor.fetchall():
            yield value

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001 - close must never mask a result
            return

    @property
    def silo_name(self) -> str:
        """The label the orchestrator keys ``manifest`` entries on.

        Every connector exposes it (see ``SQLiteConnector.silo_name``); the
        traversal in ``matching/orchestrator.py`` reads it to build each silo's
        manifest, and without it a weave fails with
        ``Worker crashed: 'DuckDBConnector' object has no attribute 'silo_name'``
        `[M]` — which is how this was found, by running the sweep rather than the
        unit tests.
        """
        return self._silo


class _NoColumns(Exception):
    """A listed table for which the catalogue returned no columns.

    Its own type rather than a bare ``ValueError`` so the report says what
    happened: the table was listed, and its columns were not.
    """


register("duckdb", DuckDBConnector)
# Registered explicitly so `sqlalchemy+duckdb://…` reaches this connector and not
# SQLAlchemy's emulation. The registry matches exact schemes before falling back
# to the `sqlalchemy+` prefix, so this entry is what makes the documented URI
# form mean the native path.
register("sqlalchemy+duckdb", DuckDBConnector)

__all__ = ["DuckDBConnector", "DEFAULT_SCHEMA", "SYSTEM_SCHEMAS", "SYSTEM_CATALOGS"]
