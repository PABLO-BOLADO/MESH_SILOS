"""Integration tests against the synthetic bank fixture."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from mesh_silos.connectors import open_silo
from mesh_silos.matching import weave


class TestSyntheticBank(unittest.TestCase):
    """End-to-end weave on the synthetic bank's six silos."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.fx_dir = Path(tempfile.mkdtemp(prefix="mesh_silos_fx_"))
        from tests.fixtures.synthetic_bank.build_fixture import build
        build(cls.fx_dir)

    def setUp(self) -> None:
        self.silos = [
            ("customers_es", self.fx_dir / "customers_es.sqlite"),
            ("customers_pt", self.fx_dir / "customers_pt.sqlite"),
            ("crm_export",   self.fx_dir / "crm_export.csv"),
            ("kyc_records",  self.fx_dir / "kyc_records.json"),
            ("accounts",     self.fx_dir / "accounts.parquet"),
            ("branches",     self.fx_dir / "branches.csv"),
        ]

    def test_weave_produces_at_least_six_match_pairs(self):
        connectors = [open_silo(str(uri), name=name) for name, uri in self.silos]
        try:
            graph = weave(connectors)
        finally:
            for c in connectors:
                c.close()

        by = graph.by_promotion()
        n_match = len(by.get("MATCH", []))
        self.assertGreaterEqual(
            n_match, 6,
            f"expected ≥6 MATCH pairs, got {n_match}: {[p.to_dict() for p in by.get('MATCH', [])]}",
        )

    def test_email_columns_match_across_silos(self):
        connectors = [open_silo(str(uri), name=name) for name, uri in self.silos]
        try:
            graph = weave(connectors)
        finally:
            for c in connectors:
                c.close()

        match_pairs = graph.pairs_with_promotion("MATCH")
        # Find at least one email ↔ email MATCH.
        email_match = False
        for p in match_pairs:
            if p.left.column.lower() in ("email", "contact_email", "email_contact") and \
               p.right.column.lower() in ("email", "contact_email", "email_contact"):
                email_match = True
                break
        self.assertTrue(email_match, f"no email↔email MATCH in {len(match_pairs)} pairs")

    def test_iban_columns_match_between_customers_and_accounts(self):
        connectors = [open_silo(str(uri), name=name) for name, uri in self.silos]
        try:
            graph = weave(connectors)
        finally:
            for c in connectors:
                c.close()

        match_pairs = graph.pairs_with_promotion("MATCH")
        iban_match = any(
            p.left.column == "iban" and p.right.column == "iban"
            for p in match_pairs
        )
        self.assertTrue(iban_match)


class TestFixtureDeterminism(unittest.TestCase):
    """The fixture must be deterministic across rebuilds."""

    def test_rebuild_yields_identical_files(self):
        from tests.fixtures.synthetic_bank.build_fixture import build
        import tempfile, hashlib

        a = Path(tempfile.mkdtemp())
        b = Path(tempfile.mkdtemp())
        try:
            build(a)
            build(b)

            def _hashes(d: Path) -> dict[str, str]:
                out = {}
                for p in sorted(d.glob("*")):
                    if p.is_file():
                        out[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
                return out

            self.assertEqual(_hashes(a), _hashes(b))
        finally:
            import shutil
            shutil.rmtree(a, ignore_errors=True)
            shutil.rmtree(b, ignore_errors=True)


class TestOrchestratorRefusesPayroll(unittest.TestCase):
    """The orchestrator must mark payroll-class columns as EXCLUDED."""

    def test_payroll_columns_are_excluded(self):
        import tempfile
        from tests.fixtures.synthetic_bank.build_fixture import build
        from mesh_silos.connectors.sqlite_connector import SQLiteConnector

        fx = Path(tempfile.mkdtemp())
        try:
            build(fx)
            # Augment the SQLite with a payroll table.
            import sqlite3
            db = fx / "payroll.sqlite"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE nominas (id TEXT, salario_bruto TEXT, irpf TEXT)")
            for i in range(3):
                conn.execute(
                    "INSERT INTO nominas VALUES (?, ?, ?)",
                    (f"P-{i}", f"{1000 + i}", "10"),
                )
            conn.commit()
            conn.close()

            c1 = SQLiteConnector(str(fx / "customers_es.sqlite"), "customers_es")
            c2 = SQLiteConnector(str(db), "payroll")
            try:
                graph = weave([c1, c2])
            finally:
                c1.close()
                c2.close()

            self_pairs = [p for p in graph.all_pairs()
                          if p.left.silo == p.right.silo == "payroll"]
            self.assertTrue(self_pairs, "no payroll audit entry recorded")
            self.assertTrue(
                any(e.evidence_type.value == "EXCLUSION" for p in self_pairs for e in p.evidence),
                "no EXCLUSION evidence for payroll column",
            )
        finally:
            import shutil
            shutil.rmtree(fx, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()