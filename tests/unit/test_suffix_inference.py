"""A bare path must open, for every extension the inference table names.

The module docstring promised extension inference; six extensions raised
"Cannot infer connector" -- `.jsonl`, `.ndjson`, `.xlsx`, `.xlsm`,
`.sqlite3`, `.db`. Exactly the formats where a user is most likely to
just hand over the file.

Two assertions, and the second is the one that matters going forward:
every extension opens a *real* file of that type, and every scheme the
table names is actually registered. The second is what stops the next
connector from gaining a format without the table learning it.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from mesh_silos.connectors import inferred_schemes, open_silo, registered_schemes


def _xlsx_bytes() -> bytes:
    """A minimal OOXML workbook the spreadsheet connector accepts."""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
        'officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-'
        'officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>id</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>1</t></is></c></row>'
        "</sheetData></worksheet>"
    )
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet)
    return buf.getvalue()


class TestBarePathInference(unittest.TestCase):

    def setUp(self):
        self._tmp = TemporaryDirectory(prefix="mesh_silos_infer_")
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, suffix: str) -> Path:
        path = self.root / f"data.{suffix}"
        if suffix in ("csv", "tsv"):
            sep = "\t" if suffix == "tsv" else ","
            path.write_text(f"id{sep}1\n", encoding="utf-8")
        elif suffix == "json":
            path.write_text(json.dumps([{"id": 1}]), encoding="utf-8")
        elif suffix in ("jsonl", "ndjson"):
            path.write_text(json.dumps({"id": 1}) + "\n", encoding="utf-8")
        elif suffix in ("parquet", "pq"):
            import pyarrow as pa
            import pyarrow.parquet as pq

            pq.write_table(pa.table({"id": [1, 2, 3]}), path)
        elif suffix in ("xlsx", "xlsm"):
            path.write_bytes(_xlsx_bytes())
        elif suffix in ("sqlite", "sqlite3", "db"):
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE t (a TEXT)")
            con.execute("INSERT INTO t VALUES ('1')")
            con.commit()
            con.close()
        elif suffix == "duckdb":
            # v0.8.68: a DuckDB file is an ordinary silo, and `silo add x.duckdb`
            # must route where `duckdb:x.duckdb` does. Skipped rather than failed
            # when the optional driver is absent, because the inference table is
            # still correct on a machine that cannot open one — the same rule the
            # rest of the suite uses for optional engines.
            duckdb = pytest.importorskip(
                "duckdb", reason='the [duckdb] extra is not installed here'
            )
            con = duckdb.connect(str(path))
            try:
                con.execute("CREATE TABLE t (a VARCHAR)")
                con.execute("INSERT INTO t VALUES ('1')")
            finally:
                con.close()
        else:  # pragma: no cover - the table and this switch must agree
            self.fail(f"no fixture rule for .{suffix}")
        return path

    def test_every_inferred_extension_opens_a_real_file(self):
        checked = 0
        for dotted in sorted(inferred_schemes()):
            suffix = dotted.lstrip(".")
            path = self._write(suffix)
            silo = open_silo(str(path), name="probe")
            try:
                self.assertTrue(
                    silo.assets(), msg=f".{suffix} opened but exposed no assets"
                )
            finally:
                silo.close()
            checked += 1
        self.assertGreaterEqual(checked, 12, "the inference table shrank")

    def test_every_inferred_scheme_is_registered(self):
        """The drift this guards: a connector gains a format, the table does not."""
        registered = set(registered_schemes())
        dangling = {ext: s for ext, s in inferred_schemes().items() if s not in registered}
        self.assertEqual(
            dangling, {}, msg="inference points at schemes that do not exist"
        )

    def test_an_unknown_extension_names_the_known_ones(self):
        with self.assertRaises(ValueError) as ctx:
            open_silo(str(self.root / "data.wat"), name="probe")
        message = str(ctx.exception)
        self.assertIn(".jsonl", message, msg="the error should list what it can infer")
        self.assertIn(".parquet", message)


if __name__ == "__main__":
    unittest.main()