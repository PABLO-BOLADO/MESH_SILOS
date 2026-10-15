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
    kind: str  # "table" | "csv" | "json_array" | "json_records" | "parquet"
    columns: tuple[str, ...]
    location: str = ""  # origin identifier for traceability
    row_count: int = -1  # -1 = unknown
    extras: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "silo": self.silo,
            "name": self.name,
            "kind": self.kind,
            "columns": list(self.columns),
            "location": self.location,
            "row_count": self.row_count,
            "extras": dict(self.extras),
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

    def iter_rows(self, asset: str) -> Iterator[dict[str, Any]]: ...

    def values(self, asset: str, column: str) -> Iterator[Any]: ...

    def close(self) -> None: ...


def list_rows(c: Connector, asset: str) -> list[dict[str, Any]]:
    """Materialise a row iterator. Convenience, not magic."""
    return list(c.iter_rows(asset))


def take_values(c: Connector, asset: str, column: str, limit: int = 1_000_000) -> list[Any]:
    """Read up to ``limit`` values for ``column`` in ``asset``.

    The default limit keeps accidental materialisation of huge columns
    bounded. Profilers are designed to work on samples anyway.
    """
    out: list[Any] = []
    for i, v in enumerate(c.values(asset, column)):
        if i >= limit:
            break
        out.append(v)
    return out
