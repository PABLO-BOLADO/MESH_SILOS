"""Tests for the .xlsx connector."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, date
from pathlib import Path

os.environ.setdefault("MESH_ALLOW_NETWORK", "1")

from mesh_silos.connectors.xlsx_connector import XlsxConnector
import mesh_silos.connectors.xlsx_connector  # noqa: F401 - registers scheme


def _build_minimal_xlsx(path: Path, sheets: dict[str, list[list]] | None = None) -> Path:
    """Create a minimal .xlsx with one or more sheets."""
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    sheets = sheets or {
        "Customers": [
            ["id", "name", "email", "amount"],
            [1, "Alice", "alice@example.com", 100.5],
            [2, "Bob", "bob@example.com", 250.0],
            [3, "Carla", "carla@example.com", None],
        ],
        "Orders": [
            ["order_id", "customer_id", "created_at"],
            ["A001", 1, datetime(2024, 1, 15, 10, 30)],
            ["A002", 2, datetime(2024, 1, 16, 11, 0)],
            ["A003", 3, date(2024, 1, 17)],
        ],
    }
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    wb.save(path)
    wb.close()
    return path


class TestXlsxConnector(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mesh_silos_xlsx_"))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_lists_every_sheet_as_asset(self):
        xlsx = self.tmp / "demo.xlsx"
        _build_minimal_xlsx(xlsx)
        c = XlsxConnector(f"xlsx:{xlsx}", silo_name="demo")
        try:
            assets = list(c.assets())
            self.assertEqual(len(assets), 2)
            names = {a.name for a in assets}
            self.assertEqual(names, {"Customers", "Orders"})
        finally:
            c.close()

    def test_schema_uses_first_row_as_header(self):
        xlsx = self.tmp / "demo.xlsx"
        _build_minimal_xlsx(xlsx)
        c = XlsxConnector(f"xlsx:{xlsx}", silo_name="demo")
        try:
            for a in c.assets():
                if a.name == "Customers":
                    self.assertEqual(a.columns, ("id", "name", "email", "amount"))
                if a.name == "Orders":
                    self.assertEqual(a.columns, ("order_id", "customer_id", "created_at"))
        finally:
            c.close()

    def test_row_count_excludes_header_and_skips_blank_rows(self):
        xlsx = self.tmp / "demo.xlsx"
        _build_minimal_xlsx(xlsx)
        c = XlsxConnector(f"xlsx:{xlsx}", silo_name="demo")
        try:
            for a in c.assets():
                if a.name == "Customers":
                    self.assertEqual(a.row_count, 3)
                if a.name == "Orders":
                    self.assertEqual(a.row_count, 3)
        finally:
            c.close()

    def test_read_returns_strings_only(self):
        xlsx = self.tmp / "demo.xlsx"
        _build_minimal_xlsx(xlsx)
        c = XlsxConnector(f"xlsx:{xlsx}", silo_name="demo")
        try:
            for a in c.assets():
                if a.name == "Customers":
                    rows = list(c.read(a))
                    self.assertEqual(len(rows), 3)
                    self.assertEqual(rows[0][0], "1")
                    self.assertEqual(rows[0][1], "Alice")
                    self.assertEqual(rows[0][2], "alice@example.com")
                    self.assertEqual(rows[0][3], "100.5")
                    self.assertEqual(rows[2][3], "")
        finally:
            c.close()

    def test_read_handles_dates_and_datetimes(self):
        xlsx = self.tmp / "demo.xlsx"
        _build_minimal_xlsx(xlsx)
        c = XlsxConnector(f"xlsx:{xlsx}", silo_name="demo")
        try:
            orders = next(a for a in c.assets() if a.name == "Orders")
            rows = list(c.read(orders))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0][2], "2024-01-15T10:30:00")
            # openpyxl normalises date -> datetime at midnight on read.
            # We accept either form.
            self.assertTrue(rows[2][2].startswith("2024-01-17"),
                            f"expected ISO date, got {rows[2][2]!r}")
        finally:
            c.close()

    def test_read_with_limit(self):
        xlsx = self.tmp / "demo.xlsx"
        _build_minimal_xlsx(xlsx)
        c = XlsxConnector(f"xlsx:{xlsx}", silo_name="demo")
        try:
            customers = next(a for a in c.assets() if a.name == "Customers")
            rows = list(c.read(customers, limit=2))
            self.assertEqual(len(rows), 2)
        finally:
            c.close()

    def test_rejects_non_xlsx_path(self):
        with self.assertRaises(ValueError):
            XlsxConnector(f"xlsx:{self.tmp / 'demo.csv'}", silo_name="x")

    def test_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            XlsxConnector(f"xlsx:{self.tmp / 'nope.xlsx'}", silo_name="x")

    def test_excel_scheme_alias_works(self):
        xlsx = self.tmp / "demo.xlsx"
        _build_minimal_xlsx(xlsx)
        c = XlsxConnector(f"excel:{xlsx}", silo_name="demo")
        try:
            self.assertGreaterEqual(len(c.assets()), 2)
        finally:
            c.close()

    def test_empty_sheet_is_skipped(self):
        xlsx = self.tmp / "demo.xlsx"
        _build_minimal_xlsx(xlsx, sheets={
            "OnlyOne": [["a", "b"], ["1", "2"]],
            "Empty": [],
        })
        c = XlsxConnector(f"xlsx:{xlsx}", silo_name="demo")
        try:
            names = {a.name for a in c.assets()}
            self.assertIn("OnlyOne", names)
            self.assertNotIn("Empty", names)
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()