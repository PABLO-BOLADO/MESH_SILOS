"""Base interface for MESH_SILOS connectors."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator, Protocol


class ReadOnlyError(RuntimeError):
    """Raised when a connector is asked to mutate user silos.

    MESH_SILOS is read-only on user data by design (MASTER_PROMPT §2.2).
    """


class ConnectorSourceError(RuntimeError):
    """Raised when a silo's bytes cannot be read as the format claimed.

    v0.8.22: a corrupt SQLite file surfaced ``sqlite3.DatabaseError``
    straight through the connector. That is a third-party type carrying
    no indication of *which* silo failed, so a caller could not answer
    "which of my six sources is broken?" without catching a driver
    exception and inspecting the message.

    The driver exception is kept as ``__cause__``, so nothing is lost —
    only the boundary is named.
    """


@dataclass(frozen=True)
class SiloAsset:
    """One table / sheet / file inside a silo."""

    silo: str
    name: str
    kind: str  # "table" | "view" | "csv" | "json_array" | "json_records" | "parquet"
    columns: tuple[str, ...]
    location: str = ""  # origin identifier for traceability
    row_count: int = -1  # -1 = unknown
    extras: dict[str, Any] = field(default_factory=dict)
    #: Physical namespace the asset lives in. Empty for a source with no
    #: schemas (CSV, SQLite, XLSX). This is part of the asset's *identity*,
    #: not decoration: a warehouse with ``ventas.orders`` and
    #: ``staging.orders`` has two different tables, and without this they
    #: collapse into one node in the evidence graph.
    schema: str = ""
    #: Outer namespace above ``schema`` (Snowflake database, BigQuery project,
    #: MSSQL catalog). Empty when the source has no catalog level.
    catalog: str = ""
    #: Columns the *source itself* declares as this table's primary key.
    #:
    #: Empty means "not declared, or not readable through the connector" — never
    #: "there is no primary key". A CSV has no constraints to read and a view
    #: usually has none; both are indistinguishable from a table that genuinely
    #: has none, so a consumer must not treat emptiness as a finding. Use
    #: :attr:`has_declared_keys` when the distinction matters.
    primary_key: tuple[str, ...] = ()
    #: Foreign keys the source declares: ``(columns, ref_schema, ref_table,
    #: ref_columns)``. Same caveat as :attr:`primary_key` — an empty tuple is
    #: absence of *information*, not information of absence.
    foreign_keys: tuple[tuple[tuple[str, ...], str, str, tuple[str, ...]], ...] = ()

    @property
    def has_declared_keys(self) -> bool:
        """Whether the source told us anything about keys at all.

        The honest discriminator between "no keys" and "no way to know". A file
        silo answers ``False``; a relational table that was reflected answers
        ``True`` even when it turned out to have no primary key, because the
        source *was* asked and answered.
        """
        return bool(self.extras.get("keys_reflected"))

    @property
    def qualified_name(self) -> str:
        """``catalog.schema.name``, dropping the empty parts.

        Equals :attr:`name` for a source with no namespace, so it is a safe
        drop-in for the bare name wherever a stable per-silo key is needed.
        """
        return ".".join(p for p in (self.catalog, self.schema, self.name) if p)

    def to_dict(self) -> dict[str, Any]:
        return {
            "silo": self.silo,
            "name": self.name,
            "schema": self.schema,
            "catalog": self.catalog,
            "kind": self.kind,
            "columns": list(self.columns),
            "location": self.location,
            "row_count": self.row_count,
            "extras": dict(self.extras),
            "primary_key": list(self.primary_key),
            "foreign_keys": [
                {
                    "columns": list(cols),
                    "ref_schema": ref_schema,
                    "ref_table": ref_table,
                    "ref_columns": list(ref_cols),
                }
                for cols, ref_schema, ref_table, ref_cols in self.foreign_keys
            ],
        }


class Connector(Protocol):
    """Protocol every connector implements.

    A connector wraps one *kind* of silo (SQLite, CSV, JSON, Parquet,
    …) and exposes:

      * ``assets``         → metadata (cheap, no row scan)
      * ``iter_rows``      → iterator of dicts (one dict per row)
      * ``values``         → iterator of values for a single column

    The connector MUST raise :class:`ReadOnlyError` on any write call.
    """

    def assets(self) -> list[SiloAsset]: ...

    def iter_rows(
        self, asset: str, *, schema: str = "", catalog: str = ""
    ) -> Iterator[dict[str, Any]]: ...

    def values(
        self,
        asset: str,
        column: str,
        *,
        schema: str = "",
        catalog: str = "",
        limit: int | None = None,
    ) -> Iterator[Any]: ...

    def close(self) -> None: ...


def list_rows(
    c: Connector, asset: str, *, schema: str = "", catalog: str = ""
) -> list[dict[str, Any]]:
    """Materialise a row iterator. Convenience, not magic."""
    return list(c.iter_rows(asset, schema=schema, catalog=catalog))


def take_values(
    c: Connector,
    asset: str,
    column: str,
    limit: int = 1_000_000,
    *,
    schema: str = "",
    catalog: str = "",
) -> list[Any]:
    """Read up to ``limit`` values for ``column`` in ``asset``.

    The default limit keeps accidental materialisation of huge columns
    bounded. Profilers are designed to work on samples anyway.
    """
    out: list[Any] = []
    for i, v in enumerate(c.values(asset, column, schema=schema, catalog=catalog, limit=limit)):
        if i >= limit:
            break
        out.append(v)
    return out
