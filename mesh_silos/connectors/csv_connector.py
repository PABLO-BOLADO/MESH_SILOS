"""CSV connector — single-asset, header-driven, dialect-sniffing."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterator

from ._scheme import strip_scheme as _strip_scheme
from .base import Connector, SiloAsset
from .registry import register

#: Encodings tried in order. AEAT / many EU government portals still
#: serve CSV in latin-1 / cp1252; we must not silently fail on them.
_ENCODING_FALLBACKS = ("utf-8-sig", "utf-8", "cp1252", "latin-1")


class CSVConnector:
    """A CSV file is one silo with one asset (the file itself)."""

    def __init__(self, uri: str, silo_name: str) -> None:
        # accept ``file+csv:///abs/path`` and ``csv:rel/path.csv``
        self._path = Path(_strip(uri))
        if not self._path.exists():
            raise FileNotFoundError(self._path)
        self._silo = silo_name
        self._uri = uri
        # Cache the dialect + encoding so we don't re-sniff three times
        # (assets / iter_rows / values all open the file).
        self._dialect, self._encoding = _sniff(self._path)

    def assets(self) -> list[SiloAsset]:
        with self._path.open("r", encoding=self._encoding, newline="") as f:
            reader = csv.reader(f, dialect=self._dialect)
            try:
                header = next(reader)
            except StopIteration:
                header = []
            rows = sum(1 for _ in reader)
        return [
            SiloAsset(
                silo=self.silo_name,
                name=self._path.name,
                kind="csv",
                columns=tuple(header),
                location=str(self._path),
                row_count=rows,
            )
        ]

    def iter_rows(
        self, asset: str, *, schema: str = "", catalog: str = ""
    ) -> Iterator[dict[str, Any]]:
        with self._path.open("r", encoding=self._encoding, newline="") as f:
            reader = csv.DictReader(f, dialect=self._dialect)
            for row in reader:
                yield {k: row.get(k) for k in reader.fieldnames or []}

    def values(
        self,
        asset: str,
        column: str,
        *,
        schema: str = "",
        catalog: str = "",
        limit: int | None = None,
    ) -> Iterator[Any]:
        with self._path.open("r", encoding=self._encoding, newline="") as f:
            reader = csv.DictReader(f, dialect=self._dialect)
            for row in reader:
                yield row.get(column)

    def close(self) -> None:
        # nothing to release
        return None

    @property
    def silo_name(self) -> str:
        return self._silo


def _sniff(path: Path) -> tuple[type[csv.Dialect], str]:
    """Sniff the CSV dialect (delimiter, quote char) and the file encoding.

    Strategy: try encodings in order. For each, run ``csv.Sniffer`` on
    the first 8 KB; if it produces a delimiter that splits the header
    into 2+ columns we keep it. Otherwise we fall back to the python
    default (comma, double-quote). If the file is empty or only one
    candidate works we still surface SOMETHING rather than raising.
    """
    for enc in _ENCODING_FALLBACKS:
        try:
            with path.open("r", encoding=enc, newline="") as f:
                sample = f.read(8192)
        except UnicodeDecodeError:
            continue
        if not sample:
            return csv.excel, enc
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            # Sniffer gave up — try the next encoding, then default.
            continue
        # Validate the sniffer: does it split the first line in 2+?
        try:
            header_cols = next(csv.reader(sample.splitlines()[:1], dialect=dialect))
        except (StopIteration, csv.Error):
            header_cols = []
        if len(header_cols) >= 2:
            return dialect, enc
    # Last resort: standard CSV (this matches pre-fix behaviour).
    return csv.excel, "utf-8"


def _strip(uri: str) -> str:
    # v0.7.9: delegates to the shared alias table so
    # ``tsv:``/``jsonl:``/``ndjson:``/``pq:`` stop leaking
    # into the filesystem path. See ``_scheme.py``.
    return _strip_scheme(uri, format="csv")


def _factory(uri: str, name: str) -> Connector:
    return CSVConnector(uri, name)


register("csv", _factory)
register("file+csv", _factory)
register("tsv", _factory)
# v0.8.19: ``file+tsv:`` is in the shared prefix table and was
# advertised there, but never registered, so ``open_silo("file+tsv:x")``
# raised while ``file+csv:x`` worked. Registering it is the half of the
# fix that made the table a contract.
register("file+tsv", _factory)
