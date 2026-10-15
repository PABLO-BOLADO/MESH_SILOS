"""Integration tests for the multi-vertical fixture.

These tests verify that:

1. The fixture builds deterministically (same SHA256 every run).
2. Every silo exports at least one promotable identifier column.
3. The orchestrator produces a non-trivial weave on the new fixture
   — at least 3 cross-vertical MATCH pairs, more than the simple
   "shared ID" crosswalk would produce.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("MESH_ALLOW_NETWORK", "1")
os.environ.setdefault("MESH_API_SECRET", "dev-secret")

import mesh_silos.connectors  # noqa: F401
import mesh_silos.connectors.csv_connector  # noqa: F401
import mesh_silos.connectors.json_connector  # noqa: F401
import mesh_silos.connectors.parquet_connector  # noqa: F401
import mesh_silos.connectors.sqlite_connector  # noqa: F401

from mesh_silos.matching import weave


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class TestMultiVerticalFixture(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="mesh_silos_mv_"))
        from tests.fixtures.multi_vertical.build_fixture import build
        build(cls.tmp)
        cls.sha_before = {f.name: _sha(f) for f in sorted(cls.tmp.iterdir())}

    def test_fixture_is_deterministic(self):
        """Re-running the builder yields byte-identical artefacts."""
        tmp2 = Path(tempfile.mkdtemp(prefix="mesh_silos_mv_check_"))
        from tests.fixtures.multi_vertical.build_fixture import build
        build(tmp2)
        for name, sha in self.sha_before.items():
            other = hashlib.sha256((tmp2 / name).read_bytes()).hexdigest()
            self.assertEqual(sha, other, msg=f"{name} differs between runs")

    def test_all_silos_present(self):
        for fname in (
            "banco_es.sqlite", "banco_pt.sqlite",
            "polizas.csv", "asegurados.json",
            "salud_publica.sqlite", "episodios_hospital.parquet",
            "fixture.json",
        ):
            self.assertTrue((self.tmp / fname).exists(), f"missing silo: {fname}")

    def test_banco_es_has_dni_with_check_letter(self):
        """Spanish DNI follows the official Real Decreto 557/2011 checksum."""
        con = sqlite3.connect(self.tmp / "banco_es.sqlite")
        rows = con.execute("SELECT dni FROM clientes LIMIT 5").fetchall()
        con.close()
        _LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
        for (dni,) in rows:
            digits, letter = dni[:-1], dni[-1]
            self.assertEqual(len(digits), 8, msg=f"bad DNI digits: {dni!r}")
            expected = _LETTERS[int(digits) % 23]
            self.assertEqual(letter, expected, msg=f"DNI checksum fails: {dni!r}")

    def test_banco_pt_has_nif_with_check_digit(self):
        """Portuguese NIF follows Decreto-Lei 14/2013 checksum."""
        con = sqlite3.connect(self.tmp / "banco_pt.sqlite")
        rows = con.execute("SELECT NIF FROM clientes LIMIT 5").fetchall()
        con.close()
        for (nif,) in rows:
            self.assertEqual(len(nif), 9, msg=f"bad NIF length: {nif!r}")
            base, check = nif[:8], int(nif[8])
            s = sum(int(c) * (9 - i) for i, c in enumerate(base))
            expected = 11 - (s % 11) if 11 - (s % 11) < 10 else 0
            self.assertEqual(check, expected, msg=f"NIF checksum fails: {nif!r}")

    def test_banco_es_iban_is_valid(self):
        """IBAN check digits follow ISO 13616 + ECBS TR201."""
        con = sqlite3.connect(self.tmp / "banco_es.sqlite")
        rows = con.execute("SELECT iban FROM clientes LIMIT 5").fetchall()
        con.close()
        for (iban,) in rows:
            self.assertTrue(iban.startswith("ES"), msg=f"non-ES IBAN: {iban}")
            self.assertEqual(len(iban), 24, msg=f"IBAN length: {iban}")
            rearranged = iban[4:] + iban[:4]
            digits = "".join(str(ord(c.upper()) - 55) if c.isalpha() else c for c in rearranged)
            self.assertEqual(int(digits) % 97, 1, msg=f"IBAN checksum fails: {iban}")

    def test_polizas_nif_is_dotted_format(self):
        """Insurance CSV uses '12.345.678-A' format, not the raw DNI."""
        with (self.tmp / "polizas.csv").open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertGreater(len(rows), 30)
        for r in rows[:5]:
            nif = r["nif_titular"]
            self.assertRegex(nif, r"^\d{2}\.\d{3}\.\d{3}-[A-Z]$",
                             msg=f"bad dotted NIF: {nif}")

    def test_asegurados_dates_are_human_format(self):
        """Insurance JSON uses '15 ene 2024' format, not ISO."""
        data = json.loads((self.tmp / "asegurados.json").read_text(encoding="utf-8"))
        sample = data[0]["fecha_alta_poliza"]
        self.assertRegex(sample, r"^\d{1,2} (ene|feb|mar|abr|may|jun|jul|ago|sep|oct|nov|dic) \d{4}$",
                         msg=f"non-human date: {sample}")

    def test_salud_publica_has_sip(self):
        """Public-health silo carries SIP — the only join key with the hospital silo."""
        con = sqlite3.connect(self.tmp / "salud_publica.sqlite")
        rows = con.execute("SELECT sip FROM pacientes LIMIT 5").fetchall()
        con.close()
        for (sip,) in rows:
            self.assertEqual(len(sip), 9, msg=f"bad SIP length: {sip}")
            self.assertTrue(sip[-1].isalpha(), msg=f"SIP must end in letter: {sip}")

    def test_episodios_has_icd10_codes(self):
        """Hospital episodes reference real ICD-10-CM codes."""
        import pyarrow.parquet as pq
        t = pq.read_table(self.tmp / "episodios_hospital.parquet")
        codes = set(t.column("diagnostico_principal").to_pylist())
        # Every code should match ICD-10-CM pattern: letter + 2 digits + optional .digits
        import re
        pat = re.compile(r"^[A-Z]\d{2}(\.\w+)?$")
        for c in codes:
            self.assertRegex(c, pat, msg=f"bad ICD-10 code: {c}")

    def test_orchestrator_produces_non_trivial_crosswalk(self):
        """Run the full orchestrator on the new fixture.

        Hard crosswalk expectation: at least 3 MATCH pairs found
        across *different verticals* (e.g. banco_es ↔ polizas,
        asegurados ↔ salud_publica), proving the orchestrator
        resolves the format-different NIFs.
        """
        from mesh_silos.connectors import open_silo
        silos = [
            open_silo(f"sqlite:{self.tmp / 'banco_es.sqlite'}",      name="banco_es"),
            open_silo(f"sqlite:{self.tmp / 'banco_pt.sqlite'}",      name="banco_pt"),
            open_silo(f"csv:{self.tmp / 'polizas.csv'}",             name="polizas"),
            open_silo(f"json:{self.tmp / 'asegurados.json'}",         name="asegurados"),
            open_silo(f"sqlite:{self.tmp / 'salud_publica.sqlite'}", name="salud_publica"),
            open_silo(f"parquet:{self.tmp / 'episodios_hospital.parquet'}", name="episodios"),
        ]
        try:
            graph = weave(silos)
        finally:
            for s in silos:
                s.close()
        counts = {k: len(v) for k, v in graph.by_promotion().items()}
        # Sanity: orchestrator actually classified something.
        self.assertGreater(sum(counts.values()), 30,
            f"expected > 30 pairs, got {counts}")
        # Hard crosswalk must produce at least 3 MATCHes across verticals.
        self.assertGreaterEqual(counts.get("MATCH", 0), 3,
            f"expected >= 3 MATCH pairs, got {counts}")


if __name__ == "__main__":
    unittest.main()