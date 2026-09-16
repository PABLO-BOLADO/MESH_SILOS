"""CSV connector — single-asset, header-driven, dialect-sniffing."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterator

from .base import Connector, SiloAsset
from .registry import register


class CSVConnector:
    """A CSV file is one silo with one asset (the file itself)."""

    def __init__(self, uri: str, silo_name: str) -> None:
        # accept ``file+csv:///abs/path`` and ``csv:rel/path.csv``
        self._path = Path(_strip(uri))
        if not self._path.exists():
            raise FileNotFoundError(self._path)
        self._silo = silo_name
        self._uri = uri

    def assets(self) -> list[SiloAsset]:
        with self._path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            try:
                header = next(reader)
            except StopIteration:
                header = []
            rows = sum(1 for _ in reader)
        return [SiloAsset(
            silo=self.silo_name,
            name=self._path.name,
            kind="csv",
            columns=tuple(header),
            location=str(self._path),
            row_count=rows,
        )]

    def iter_rows(self, asset: str) -> Iterator[dict[str, Any]]:
        with self._path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                yield {k: row.get(k) for k in reader.fieldnames or []}

    def values(self, asset: str, column: str) -> Iterator[Any]:
        with self._path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                yield row.get(column)

    def close(self) -> None:
        # nothing to release
        return None

    @property
    def silo_name(self) -> str:
        return self._silo


def _strip(uri: str) -> str:
    if "://" in uri:
        return uri.split("://", 1)[1]
    if uri.startswith("file+csv:"):
        return uri[len("file+csv:"):]
    if uri.startswith("csv:"):
        return uri[len("csv:"):]
    return uri


def _factory(uri: str, name: str) -> Connector:
    return CSVConnector(uri, name)


register("csv", _factory)
register("file+csv", _factory)
register("tsv", _factory)