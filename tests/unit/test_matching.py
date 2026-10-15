"""Unit tests for the matching workers + orchestrator + evidence graph."""

from __future__ import annotations

import unittest

from mesh_silos.connectors.base import SiloAsset
from mesh_silos.core import (
    CType,
    ColumnRef,
    DistSignature,
    Evidence,
    EvidenceType,
    PII,
)
from mesh_silos.matching.evidence_graph import EvidenceGraph
from mesh_silos.matching.workers.base import ColumnMeta
from mesh_silos.matching.workers.identifier_worker import IdentifierWorker


def _sig(ctype: CType, pii: PII = PII.NONE) -> DistSignature:
    return DistSignature(
        n=100, n_null=0, n_uniq_estimate=95, lang=None,
        pii=pii, ctype=ctype,
    )


def _meta(silo: str, asset: str, col: str, ctype: CType) -> ColumnMeta:
    asset_obj = SiloAsset(
        silo=silo, name=asset, kind="table",
        columns=(col,), location="mem", row_count=100,
    )
    return ColumnMeta(asset=asset_obj, column=col, header=col, signature=_sig(ctype))


class TestIdentifierWorker(unittest.TestCase):

    def test_promotes_same_email(self):
        w = IdentifierWorker()
        a = _meta("bank_es", "customers_es", "email", CType.EMAIL)
        b = _meta("crm", "crm_export", "contact_email", CType.EMAIL)
        evs = list(w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].evidence_type, EvidenceType.IDENTIFIER)
        self.assertEqual(evs[0].score, 1.0)

    def test_promotes_same_iban(self):
        w = IdentifierWorker()
        a = _meta("bank_es", "customers_es", "iban", CType.IBAN)
        b = _meta("core", "accounts", "iban", CType.IBAN)
        evs = list(w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].evidence_type, EvidenceType.IDENTIFIER)

    def test_promotes_nif_es_nif_pt_cross_country(self):
        w = IdentifierWorker()
        a = _meta("bank_es", "customers_es", "dni", CType.NIF_ES)
        b = _meta("bank_pt", "clientes_pt", "nif", CType.NIF_PT)
        evs = list(w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].evidence_type, EvidenceType.IDENTIFIER)
        self.assertEqual(evs[0].score, 0.85)

    def test_does_not_promote_weak_id(self):
        w = IdentifierWorker()
        a = _meta("bank_es", "customers_es", "id_weak", CType.ID_WEAK)
        b = _meta("core", "accounts", "id_weak", CType.ID_WEAK)
        evs = list(w.evidence(a, b))
        self.assertEqual(evs, [])

    def test_does_not_promote_different_strong_types(self):
        w = IdentifierWorker()
        a = _meta("bank_es", "customers_es", "email", CType.EMAIL)
        b = _meta("bank_es", "customers_es", "phone", CType.PHONE_E164)
        evs = list(w.evidence(a, b))
        self.assertEqual(evs, [])

    def test_candidates_filters_weak_types(self):
        w = IdentifierWorker()
        metas = [
            _meta("a", "t", "email", CType.EMAIL),
            _meta("a", "t", "phone", CType.PHONE_E164),
            _meta("b", "t", "email", CType.EMAIL),
            _meta("b", "t", "weak", CType.ID_WEAK),
        ]
        pairs = list(w.candidates(metas))
        # ID_WEAK at index 3 must NOT participate; emails and phones do.
        self.assertIn((0, 2), pairs)  # email ↔ email
        self.assertIn((0, 1), pairs)  # email ↔ phone (will not promote later)
        self.assertIn((1, 2), pairs)  # phone ↔ email (mirror)
        self.assertNotIn((0, 3), pairs)
        self.assertNotIn((2, 3), pairs)
        self.assertNotIn((1, 3), pairs)


class TestEvidenceGraph(unittest.TestCase):

    def test_add_and_promotion(self):
        g = EvidenceGraph()
        left = ColumnRef(silo="a", asset="t", column="email")
        right = ColumnRef(silo="b", asset="t", column="email")
        g.add(left, right, Evidence(
            worker_id="identifier_worker_v1", score=1.0,
            rationale="both are email", evidence_type=EvidenceType.IDENTIFIER,
        ))
        pairs = list(g.all_pairs())
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0].promotion, "MATCH")
        self.assertEqual(g.by_promotion()["MATCH"][0].left.column, "email")

    def test_aggregates_evidence(self):
        g = EvidenceGraph()
        left = ColumnRef(silo="a", asset="t", column="x")
        right = ColumnRef(silo="b", asset="t", column="y")
        g.add(left, right, Evidence("w", 0.5, "x", EvidenceType.DISTRIBUTION))
        g.add(left, right, Evidence("w", 0.5, "y", EvidenceType.PATTERN))
        pairs = list(g.all_pairs())
        self.assertEqual(len(pairs), 1)
        self.assertEqual(len(pairs[0].evidence), 2)
        self.assertEqual(pairs[0].promotion, "CANDIDATE_LIKELY")


if __name__ == "__main__":
    unittest.main()