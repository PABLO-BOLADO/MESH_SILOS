"""Parquet connector — wraps ``pyarrow``."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

try:
    import pyarrow.parquet as pq
except ImportError as exc:  # pragma: no cover
    raise SystemExit("pyarrow is required for the Parquet connector. Install with `uv pip install pyarrow`.") from exc

from ._scheme import strip_scheme as _strip_scheme
from .base import Connector, SiloAsset
from .registry import register


class ParquetConnector:
    """One Parquet file is one silo with one asset."""

    def __init__(self, uri: str, silo_name: str) -> None:
        self._path = Path(_strip(uri))
        if not self._path.exists():
            raise FileNotFoundError(self._path)
        self._silo = silo_name
        self._uri = uri
        self._table = pq.read_table(self._path)
        self._names = list(self._table.column_names)

    def assets(self) -> list[SiloAsset]:
        return [
            SiloAsset(
                silo=self.silo_name,
                name=self._path.name,
                kind="parquet",
                columns=tuple(self._names),
                location=str(self._path),
                row_count=int(self._table.num_rows),
            )
        ]

    def iter_rows(
        self, asset: str, *, schema: str = "", catalog: str = ""
    ) -> Iterator[dict[str, Any]]:
        for batch in self._table.to_batches():
            cols = batch.columns
            names = batch.column_names
            for i in range(batch.num_rows):
                yield {names[j]: cols[j][i].as_py() for j in range(len(names))}

    def values(
        self,
        asset: str,
        column: str,
        *,
        schema: str = "",
        catalog: str = "",
        limit: int | None = None,
    ) -> Iterator[Any]:
        col = self._table.column(column)
        for v in col:
            yield v.as_py()

    def close(self) -> None:
        return None

    @property
    def silo_name(self) -> str:
        return self._silo


def _strip(uri: str) -> str:
    # v0.7.9: delegates to the shared alias table so
    # ``tsv:``/``jsonl:``/``ndjson:``/``pq:`` stop leaking
    # into the filesystem path. See ``_scheme.py``.
    return _strip_scheme(uri, format="parquet")


def _factory(uri: str, name: str) -> Connector:
    return ParquetConnector(uri, name)


register("parquet", _factory)
register("file+parquet", _factory)
register("pq", _factory)
