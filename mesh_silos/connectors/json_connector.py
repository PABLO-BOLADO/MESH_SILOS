"""JSON connector — supports records (``list[dict]``) and JSON-Lines."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

from ._scheme import strip_scheme as _strip_scheme
from .base import Connector, SiloAsset
from .registry import register


class JSONConnector:
    """Reads ``list[dict]`` (records) or ``{"records": [...]}``.

    For JSON-Lines (.jsonl/.ndjson), use :class:`JSONLConnector`.
    """

    def __init__(self, uri: str, silo_name: str) -> None:
        self._path = Path(_strip(uri))
        if not self._path.exists():
            raise FileNotFoundError(self._path)
        self._silo = silo_name
        self._uri = uri
        self._payload = self._load()

    def _load(self) -> Any:
        # v0.8.19: ``utf-8-sig``, not ``utf-8``. Excel and most EU
        # government portals still export JSON with a UTF-8 BOM, and the
        # CSV connector already tolerated one via its ``utf-8-sig``
        # encoding fallback — the same bytes were readable as CSV and
        # unreadable as JSON. ``utf-8-sig`` also decodes BOM-less UTF-8,
        # so it changes nothing for files that never had one.
        text = self._path.read_text(encoding="utf-8-sig")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            # Try NDJSON as a fallback.
            records = []
            for i, line in enumerate(text.splitlines(), start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError as inner:
                    raise json.JSONDecodeError(
                        f"Line {i} is not valid JSON: {inner.msg}",
                        inner.doc,
                        inner.pos,
                    ) from inner
            if records:
                return records
            raise exc

    def assets(self) -> list[SiloAsset]:
        records = self._records()
        cols: list[str] = []
        seen: set[str] = set()
        for r in records:
            for k in r.keys():
                if k not in seen:
                    seen.add(k)
                    cols.append(k)
        kind = "json_records" if isinstance(self._payload, list) else "json_wrapped"
        return [
            SiloAsset(
                silo=self.silo_name,
                name=self._path.name,
                kind=kind,
                columns=tuple(cols),
                location=str(self._path),
                row_count=len(records),
            )
        ]

    def iter_rows(
        self, asset: str, *, schema: str = "", catalog: str = ""
    ) -> Iterator[dict[str, Any]]:
        for row in self._records():
            yield dict(row)

    def values(
        self,
        asset: str,
        column: str,
        *,
        schema: str = "",
        catalog: str = "",
        limit: int | None = None,
    ) -> Iterator[Any]:
        for row in self._records():
            if isinstance(row, dict):
                yield row.get(column)

    def close(self) -> None:
        return None

    @property
    def silo_name(self) -> str:
        return self._silo

    def _records(self) -> list[dict[str, Any]]:
        if isinstance(self._payload, list):
            return [r for r in self._payload if isinstance(r, dict)]
        if isinstance(self._payload, dict):
            # pick the first list-of-dicts we find
            for v in self._payload.values():
                if isinstance(v, list) and all(isinstance(x, dict) for x in v):
                    return list(v)
        return []


def _strip(uri: str) -> str:
    # v0.7.9: delegates to the shared alias table so
    # ``tsv:``/``jsonl:``/``ndjson:``/``pq:`` stop leaking
    # into the filesystem path. See ``_scheme.py``.
    return _strip_scheme(uri, format="json")


def _factory(uri: str, name: str) -> Connector:
    return JSONConnector(uri, name)


register("json", _factory)
register("file+json", _factory)
register("jsonl", _factory)
register("ndjson", _factory)
