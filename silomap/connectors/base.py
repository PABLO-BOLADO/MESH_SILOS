"""Base interface for silomap connectors."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Protocol


class ReadOnlyError(RuntimeError):
    """Raised when a connector is asked to mutate user silos.

    silomap is read-only on user data by design (MASTER_PROMPT §2.2).
    """


@dataclass(frozen=True)
class SiloAsset:
    """One table / sheet / file inside a silo."""

    silo: str
    name: str
    kind: str            # "table" | "csv" | "json_array" | "json_records" | "parquet"
    columns: tuple[str, ...]
    location: str = ""   # origin identifier for traceability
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