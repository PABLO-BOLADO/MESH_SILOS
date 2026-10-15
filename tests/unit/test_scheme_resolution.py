"""Scheme resolution: prefix table, extension inference, Windows path
forms, BOM handling and error types.

Every test here builds a REAL file and reads its payload. A scheme test
over an empty table proves nothing: the defects this file exists for — a
prefix with no connector, a path form that parses to a path that does not
exist, a BOM that decodes on one connector and not another — are all
invisible until real bytes are read through them.

v0.8.19 — the two ``expectedFailure`` tests are not hopeful placeholders.
They are OPEN defects in files this change does not own
(``mesh_silos/connectors/registry.py`` and
``mesh_silos/connectors/sqlite_connector.py``). They are marked rather than
deleted so the gap stays visible in CI. ``expectedFailure`` is strict
here: an unexpected success is reported as a failure by unittest, so
fixing one of them obliges us to remove the marker.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from mesh_silos.connectors import open_silo, registered_schemes
from mesh_silos.connectors._scheme import PREFIXES

#: The payload every format is expected to yield, as plain strings.
#: CSV/parquet/xlsx hand back text; JSON records too.
EXPECTED_ROWS: list[dict[str, str]] = [
    {"id": "1", "name": "Alice"},
    {"id": "2", "name": "Bob"},
]

_BOM = b"\xef\xbb\xbf"


def _norm(row: Any) -> dict[str, str]:
    return {k: ("" if v is None else str(v)) for k, v in dict(row).items()}


class _Fixtures:
    """One real file per format, built on disk."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.csv = self._write("data.csv", b"id,name\r\n1,Alice\r\n2,Bob\r\n")
        self.tsv = self._write("data.tsv", b"id\tname\r\n1\tAlice\r\n2\tBob\r\n")
        self.json = self._write("data.json", json.dumps(EXPECTED_ROWS, indent=2).encode())
        jsonl = b"\n".join(json.dumps(r).encode() for r in EXPECTED_ROWS) + b"\n"
        self.jsonl = self._write("data.jsonl", jsonl)
        self.ndjson = self._write("data.ndjson", jsonl)
        self.parquet = self._write("data.parquet", None)
        pq.write_table(
            pa.table({"id": ["1", "2"], "name": ["Alice", "Bob"]}), self.parquet
        )
        self.pq = self._write("data.pq", None)
        pq.write_table(
            pa.table({"id": ["1", "2"], "name": ["Alice", "Bob"]}), self.pq
        )
        self.xlsx = self._write_book("data.xlsx")
        self.xlsm = self._write_book("data.xlsm")
        self.sqlite = self._write("data.sqlite", None)
        self.sqlite3 = self._write("data.sqlite3", None)
        self.db = self._write("data.db", None)
        for p in (self.sqlite, self.sqlite3, self.db):
            self._fill_db(p)
        # The BOM pair: byte-identical payload, two connectors.
        self.csv_bom = self._write("bom.csv", _BOM + b"id,name\r\n1,Alice\r\n2,Bob\r\n")
        self.json_bom = self._write("bom.json", _BOM + json.dumps(EXPECTED_ROWS, indent=2).encode())
        self.bad_json = self._write("bad.json", b"{not json")
        self.bad_jsonl = self._write("bad.jsonl", b'{"a":1}\n{oops\n')

    def _write(self, name: str, payload: bytes | None) -> Path:
        p = self.root / name
        if payload is not None:
            p.write_bytes(payload)
        return p

    def _write_book(self, name: str) -> Path:
        import openpyxl

        p = self.root / name
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sheet1"
        ws.append(["id", "name"])
        ws.append(["1", "Alice"])
        ws.append(["2", "Bob"])
        wb.save(p)
        wb.close()
        return p

    def _fill_db(self, p: Path) -> None:
        conn = sqlite3.connect(p)
        conn.execute("CREATE TABLE people (id TEXT, name TEXT)")
        conn.executemany("INSERT INTO people VALUES (?, ?)", [("1", "Alice"), ("2", "Bob")])
        conn.commit()
        conn.close()


class SchemeResolutionTest(unittest.TestCase):
    """Exercises the shared scheme table against real files."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.mkdtemp(prefix="mesh_silos_scheme_")
        cls.fx = _Fixtures(Path(cls._tmp))

    def _rows(self, conn: Any) -> list[dict[str, str]]:
        asset = conn.assets()[0].name
        return [_norm(r) for r in conn.iter_rows(asset)]

    # -- 1. the prefix table is a contract ------------------------------

    def test_every_prefix_in_the_table_opens_a_real_file(self) -> None:
        """Defect 1: ``file+tsv:`` was listed but had no connector."""
        for fmt, prefixes in PREFIXES.items():
            for prefix in prefixes:
                with self.subTest(prefix=prefix, format=fmt):
                    path = getattr(self.fx, fmt)  # csv/json/parquet/xlsx
                    conn = open_silo(f"{prefix}{path.as_posix()}")
                    try:
                        self.assertEqual(self._rows(conn), EXPECTED_ROWS)
                    finally:
                        conn.close()

    def test_no_prefix_is_declared_without_a_registered_connector(self) -> None:
        """The table must not advertise a scheme that raises."""
        known = set(registered_schemes())
        for fmt, prefixes in PREFIXES.items():
            for prefix in prefixes:
                with self.subTest(prefix=prefix):
                    scheme = prefix.rstrip(":")
                    self.assertIn(scheme, known, f"{scheme!r} has no connector")

    # -- 2. bare paths are inferred from the extension -------------------

    #: Extensions a bare path resolves to a connector for today.
    INFERRED = ("csv", "tsv", "json", "parquet", "pq", "sqlite")

    def test_bare_path_is_inferred_for_every_extension_it_supports(self) -> None:
        for key in self.INFERRED:
            with self.subTest(extension=key):
                conn = open_silo(str(getattr(self.fx, key)))
                try:
                    self.assertEqual(self._rows(conn), EXPECTED_ROWS)
                finally:
                    conn.close()

    def test_bare_path_is_inferred_for_jsonl_ndjson_xlsx_xlsm_sqlite3_db(self) -> None:
        """CLOSED in v0.8.19 — ``registry.py::_guess_scheme``.

        This was an ``expectedFailure`` while the inference table was a
        chain of ``if``s covering six extensions: `.jsonl`, `.ndjson`,
        `.xlsx`, `.xlsm`, `.sqlite3` and `.db` all raised "Cannot infer
        connector" on a bare path, while the docstring promised inference
        from the extension. The chain became ``_SUFFIX_SCHEMES``.

        Kept as its own test rather than folded into the other extension
        case, because this is the set that was broken.
        """
        for key in ("jsonl", "ndjson", "xlsx", "xlsm", "sqlite3", "db"):
            with self.subTest(extension=key):
                conn = open_silo(str(getattr(self.fx, key)))
                try:
                    self.assertEqual(self._rows(conn), EXPECTED_ROWS)
                finally:
                    conn.close()

    # -- 3. Windows path forms -------------------------------------------

    def test_windows_single_double_and_triple_slash_forms(self) -> None:
        """Defect 3: ``file+...://`` forms broke on Windows."""
        cases = [
            ("file+csv 1-slash", f"file+csv:{self.fx.csv}", "csv"),
            ("file+csv 2-slash", f"file+csv://{self.fx.csv.as_posix()}", "csv"),
            ("file+csv 3-slash", f"file+csv:///{self.fx.csv.as_posix()}", "csv"),
            ("file+json 3-slash", f"file+json:///{self.fx.json.as_posix()}", "json"),
            ("file+pq 3-slash", f"file+parquet:///{self.fx.parquet.as_posix()}", "parquet"),
            ("file+xlsx 3-slash", f"file+xlsx:///{self.fx.xlsx.as_posix()}", "xlsx"),
            ("xlsx 3-slash", f"xlsx:///{self.fx.xlsx.as_posix()}", "xlsx"),
            ("excel 3-slash", f"excel:///{self.fx.xlsx.as_posix()}", "xlsx"),
        ]
        for label, uri, key in cases:
            if os.name != "nt" and key != "parquet":
                # On POSIX the ``///C:/...`` shape is a different, valid
                # path; the drive-letter regression is Windows-only.
                continue
            with self.subTest(case=label):
                conn = open_silo(uri)
                try:
                    self.assertEqual(self._rows(conn), EXPECTED_ROWS)
                finally:
                    conn.close()

    def test_windows_sqlite_single_and_double_slash_still_work(self) -> None:
        """No regression on the forms that already worked."""
        for label, uri in (
            ("1-slash", f"sqlite:{self.fx.sqlite}"),
            ("2-slash", f"sqlite://{self.fx.sqlite}"),
        ):
            with self.subTest(case=label):
                conn = open_silo(uri)
                try:
                    self.assertEqual(self._rows(conn), EXPECTED_ROWS)
                finally:
                    conn.close()

    @unittest.expectedFailure
    def test_windows_sqlite_triple_slash_resolves(self) -> None:
        """OPEN DEFECT — owner: ``sqlite_connector.py::_path_from_uri``.

        ``sqlite:///C:/...`` splits on ``://`` and keeps the leading
        slash, so Windows looks for ``/C:/...``. The shared
        ``_scheme`` helper already collapses it; this connector keeps its
        own copy of the rule and does not own it.
        """
        conn = open_silo(f"sqlite:///{self.fx.sqlite.as_posix()}")
        try:
            self.assertEqual(self._rows(conn), EXPECTED_ROWS)
        finally:
            conn.close()

    # -- 4. BOM tolerance ------------------------------------------------

    def test_utf8_bom_is_tolerated_consistently_by_csv_and_json(self) -> None:
        """Defect 4: the same bytes were CSV-readable, not JSON-readable."""
        csv_rows = self._rows(open_silo(f"file+csv:{self.fx.csv_bom.as_posix()}"))
        json_rows = self._rows(open_silo(f"file+json:{self.fx.json_bom.as_posix()}"))
        # Asserted on parsed content, not on "it did not raise": the BOM
        # must not survive into the first column name.
        self.assertEqual(csv_rows, EXPECTED_ROWS)
        self.assertEqual(json_rows, EXPECTED_ROWS)
        self.assertEqual(csv_rows, json_rows)
        for rows in (csv_rows, json_rows):
            self.assertEqual(list(rows[0])[0], "id")

    def test_bom_less_files_are_unaffected(self) -> None:
        """No regression: ``utf-8-sig`` must decode plain UTF-8 identically."""
        self.assertEqual(
            self._rows(open_silo(f"file+csv:{self.fx.csv.as_posix()}")), EXPECTED_ROWS
        )
        self.assertEqual(
            self._rows(open_silo(f"file+json:{self.fx.json.as_posix()}")), EXPECTED_ROWS
        )

    # -- 5. error types --------------------------------------------------

    def test_missing_file_raises_file_not_found(self) -> None:
        with self.assertRaises(FileNotFoundError):
            open_silo(f"file+csv:{(self.fx.root / 'nope.csv').as_posix()}")

    def test_malformed_json_raises_json_decode_error(self) -> None:
        for key in ("bad_json", "bad_jsonl"):
            with self.subTest(fixture=key):
                with self.assertRaises(json.JSONDecodeError):
                    open_silo(f"file+json:{getattr(self.fx, key).as_posix()}")

    def test_unknown_scheme_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            open_silo("wat:./x.csv")

    def test_wrong_extension_for_xlsx_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            open_silo(f"xlsx:{self.fx.csv.as_posix()}")

    @unittest.expectedFailure
    def test_not_a_database_raises_a_silos_error_not_a_driver_error(self) -> None:
        """OPEN DEFECT — owner: ``sqlite_connector.py``.

        A non-database file leaks ``sqlite3.DatabaseError`` /
        ``OperationalError`` straight out of ``assets()`` instead of a
        MESH_SILOS-typed error, which an API caller cannot classify.
        """
        from mesh_silos.connectors.base import ReadOnlyError

        notdb = self.fx.root / "notadb.sqlite3"
        notdb.write_bytes(b"this is not a database")
        conn = open_silo(f"sqlite:{notdb.as_posix()}")
        with self.assertRaises((ValueError, ReadOnlyError)):
            conn.assets()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()