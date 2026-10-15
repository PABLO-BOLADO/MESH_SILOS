"""Excel .xlsx connector (read-only, multi-sheet).

Each worksheet is exposed as its own :class:`SiloAsset`. The schema
for every sheet is auto-detected from the first non-empty row; cell
values are coerced to ``str`` because :mod:`openpyxl` returns
``int`` / ``float`` / ``datetime`` for typed cells and our profiler
expects strings.

Like every other connector this one is **strictly read-only**:
opening the workbook in ``read_only=True`` mode and never calling
``save()``. The whole point of MESH_SILOS is that it never writes back
to user data.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator

from ._scheme import strip_scheme as _strip_scheme
from .base import SiloAsset
from .registry import register


def _strip(uri: str) -> str:
    """Strip the ``scheme://`` (or ``scheme:``) prefix from a connector URI.

    v0.8.19: delegates to the shared alias table instead of splitting on
    the first ``:`` itself. The local split was the last copy of the
    POSIX-only rule that made ``xlsx:///C:/data/book.xlsx`` (and every
    ``file+...://`` form) unopenable on Windows. See ``_scheme.py``.
    """
    return _strip_scheme(uri, format="xlsx")


class XlsxConnector:
    """Read every worksheet in an .xlsx as a separate asset."""

    def __init__(self, uri: str, silo_name: str) -> None:
        self._path = Path(_strip(uri))
        if self._path.suffix.lower() not in (".xlsx", ".xlsm"):
            raise ValueError(f"XlsxConnector expects .xlsx or .xlsm, got {self._path.suffix!r}")
        if not self._path.exists():
            raise FileNotFoundError(self._path)
        self._silo = silo_name
        self._uri = uri
        # Open the workbook in lazy / read-only mode.
        import openpyxl

        self._wb = openpyxl.load_workbook(self._path, read_only=True, data_only=True)
        self._sheets: list[SiloAsset] = []
        self._build_assets()

    def _build_assets(self) -> None:
        for ws in self._wb.worksheets:
            header_row: list[str] = []
            row_count = 0
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i == 0:
                    header_row = [str(c) if c is not None else "" for c in row]
                    header_row = [h.strip() for h in header_row]
                    continue
                if all(c is None for c in row):
                    continue
                row_count += 1
                # Cap the row count at 1M for the schema metadata; the
                # real count is exposed via SiloAsset.row_count, but we
                # don't want a billion-row sheet to make this O(rows).
                if row_count >= 1_000_000:
                    break
            if not header_row or not any(h for h in header_row):
                continue
            self._sheets.append(
                SiloAsset(
                    silo=self._silo,
                    name=ws.title,
                    kind="table",
                    columns=tuple(h for h in header_row if h),
                    location=str(self._path),
                    row_count=row_count,
                )
            )

    @property
    def silo_name(self) -> str:
        return self._silo

    def assets(self) -> list[SiloAsset]:
        return list(self._sheets)

    def read(self, asset: SiloAsset | str, *, limit: int | None = None):
        """Yield rows of ``asset`` as ``tuple[str, ...]``.

        ``limit`` caps the number of rows yielded (profiler only
        needs a sample; the orchestrator streams up to
        ``cfg.sample_size``).
        """
        name = asset.name if isinstance(asset, SiloAsset) else asset
        ws = self._wb[name]
        n = 0
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i == 0:
                continue
            if all(c is None for c in row):
                continue
            yield tuple(_cell_to_str(c) for c in row)
            n += 1
            if limit is not None and n >= limit:
                break

    def iter_rows(
        self, asset: str, *, schema: str = "", catalog: str = ""
    ) -> Iterator[dict[str, Any]]:
        """Protocol-compatible: yield one dict per row keyed by column."""
        ws = self._wb[asset]
        columns: list[str] = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i == 0:
                columns = [str(c) if c is not None else "" for c in row]
                continue
            if all(c is None for c in row):
                continue
            yield dict(zip(columns, (_cell_to_str(c) for c in row)))

    def values(
        self,
        asset: str,
        column: str,
        *,
        schema: str = "",
        catalog: str = "",
        limit: int | None = None,
    ) -> Iterator[Any]:
        """Protocol-compatible: yield one value per row for ``column``."""
        for row in self.iter_rows(asset):
            yield row.get(column, "")

    def close(self) -> None:
        self._wb.close()


def _cell_to_str(c) -> str:
    if c is None:
        return ""
    if isinstance(c, str):
        return c
    # ``date`` is a subclass of ``datetime`` so check it first; we
    # want ISO date strings without a trailing "T00:00:00".
    import datetime as _dt

    if isinstance(c, _dt.date) and not isinstance(c, _dt.datetime):
        return c.isoformat()
    if isinstance(c, _dt.datetime):
        return c.isoformat()
    return str(c)


def _factory(uri: str, silo_name: str) -> XlsxConnector:
    return XlsxConnector(uri, silo_name)


register("xlsx", _factory)
register("excel", _factory)
register("xlsx+file", _factory)
# v0.8.19: keeps the shared prefix table honest — ``file+xlsx:`` is
# listed there for symmetry with file+csv/json/parquet, so it has to
# resolve or the table is advertising a scheme that raises.
register("file+xlsx", _factory)
