"""Unit tests for :mod:`mesh_silos.matching.workers.value_overlap_worker` (v0.6.0).

Covers the two signals that fix the observed false-positive pattern:

* ``VALUE_OVERLAP`` — columns that genuinely share values.
* ``VALUE_DISJOINT`` — categorical columns that only *look* alike.
"""

from __future__ import annotations

import unittest

from mesh_silos.connectors.base import SiloAsset
from mesh_silos.core import CType, DistSignature, EvidenceType, PII
from mesh_silos.matching.workers.base import ColumnMeta
from mesh_silos.matching.workers.value_overlap_worker import (
    ValueOverlapWorker,
    _DISJOINT,
    _OVERLAP_STRONG,
)


def _meta(column: str, samples: list[str], *, ctype=CType.ENUM,
          n: int | None = None) -> ColumnMeta:
    asset = SiloAsset(silo="s", name="a", kind="table", columns=(column,))
    sig = DistSignature(
        n=n if n is not None else len(samples),
        n_null=0,
        n_uniq_estimate=len(set(samples)),
        lang=None,
        pii=PII.NONE,
        ctype=ctype,
        sample_values=tuple(samples),
    )
    return ColumnMeta(asset=asset, column=column, header=column, signature=sig)


class TestValueOverlapWorker(unittest.TestCase):
    def setUp(self) -> None:
        self.w = ValueOverlapWorker()

    def _types(self, left, right) -> list[EvidenceType]:
        return [e.evidence_type for e in self.w.evidence(left, right)]

    # ---- positive ------------------------------------------------------

    def test_sharing_instance_values_emits_value_overlap(self):
        """Two NIF columns sharing customers is a real entity match."""
        a = _meta("dni", ["ALFA-1", "BETA-2", "GAMA-3", "DELTA-4",
                          "EPSILON-5", "ZETA-6", "ETA-7", "THETA-8"],
                  ctype=CType.NIF_ES)
        b = _meta("nif", ["ALFA-1", "BETA-2", "GAMA-3", "DELTA-4",
                          "THETA-7", "IOTA-8", "KAPPA-9", "LAMBDA-0"],
                  ctype=CType.NIF_ES)
        evs = list(self.w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].evidence_type, EvidenceType.VALUE_OVERLAP)
        self.assertGreaterEqual(evs[0].extras["jaccard"], _OVERLAP_STRONG)

    def test_case_and_whitespace_insensitive(self):
        a = _meta("dni", ["ALFA-1", "BETA-2", "GAMA-3", "D-4",
                          "E-5", "F-6", "G-7", "H-8"], ctype=CType.NIF_ES)
        b = _meta("nif", [" alfa-1 ", "beta-2", "gama-3", "d-4",
                          "e-5", "f-6", "g-7", "z-9"], ctype=CType.NIF_ES)
        types = self._types(a, b)
        self.assertIn(EvidenceType.VALUE_OVERLAP, types)

    def test_too_few_samples_is_not_scored(self):
        a = _meta("x", ["A-1", "B-2"])
        b = _meta("y", ["A-1", "C-3"])
        self.assertEqual(self._types(a, b), [])

    # ---- the dimension guard (v0.6.0 false-positive fix) --------------

    def test_perfect_overlap_on_low_cardinality_is_vetoed(self):
        """Two city columns share all values — that is NOT identity.

        This is the observed false positive from the massive fixture:
        ``bank_a.ciudad`` and ``bank_b.ciudad`` both draw from the same
        ten-city list, so their Jaccard is 1.0. Promoting them to MATCH
        would be indefensible in front of a compliance officer.
        """
        cities = ["Madrid", "Barcelona", "Valencia", "Sevilla",
                  "Zaragoza", "Malaga", "Bilbao", "Granada", "Vigo",
                  "Alicante"]
        a = _meta("ciudad", [cities[i % 10] for i in range(60)], n=60)
        b = _meta("city", [cities[i % 10] for i in range(60)], n=60)
        evs = list(self.w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].evidence_type, EvidenceType.VALUE_DISJOINT)
        self.assertEqual(evs[0].extras["reason"], "shared_dimension_not_identity")

    def test_dimension_guard_does_not_block_high_cardinality(self):
        """High-cardinality non-identifier columns may still overlap."""
        a = _meta("codes", [f"CODE-{i}" for i in range(200)])
        b = _meta("refs", [f"CODE-{i}" for i in range(100, 300)])
        evs = list(self.w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].evidence_type, EvidenceType.VALUE_OVERLAP)

    def test_unique_per_row_column_is_an_identifier_not_a_dimension(self):
        """Regression (v0.6.1): cardinality must be judged relatively.

        ``customers_es.id`` has 60 distinct values across 60 rows. An
        absolute "few distinct values" test classified it as a lookup
        category and vetoed every pair it appeared in, which silently
        deleted all 116 CANDIDATE_LIKELY pairs from the synthetic_bank
        fixture and starved the SLM training set of its UNCERTAIN
        class. One value per row is an identifier.
        """
        a = _meta("id", [f"ES-{i:05d}" for i in range(60)])
        b = _meta("customer_code", [f"CRM-{i:05d}" for i in range(60)])
        # Neither side shares a value, and neither is a dimension.
        self.assertEqual(self._types(a, b), [])

    def test_repeated_low_cardinality_column_is_a_dimension(self):
        """The mirror case: few values over many rows IS a dimension."""
        cats = ["General", "Universitario", "Comarcal", "Infantil"]
        a = _meta("tipo", [cats[i % len(cats)] for i in range(60)])
        b = _meta("nombre", [f"Hospital {i}" for i in range(60)])
        types = self._types(a, b)
        self.assertIn(EvidenceType.VALUE_DISJOINT, types)

    def test_one_side_dimension_other_identifier_is_vetoed(self):
        """A country column next to a per-row id column is not a match.

        The guard needs only ONE side to be a dimension. Mixing a lookup
        category with an entity column can never be a real join, and the
        shape workers cannot tell them apart.
        """
        a = _meta("pais", ["ES"] * 60, n=60)
        b = _meta("id", [f"ES-{i:05d}" for i in range(60)], n=60)
        evs = list(self.w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].evidence_type, EvidenceType.VALUE_DISJOINT)
        self.assertEqual(evs[0].extras["reason"], "category_vs_other_no_overlap")

    # ---- negative ------------------------------------------------------

    def test_disjoint_enums_emit_value_disjoint(self):
        cats = ["General", "Universitario", "Comarcal", "Psiquiatrico",
                "Infantil", "Materno"]
        a = _meta("tipo", [cats[i % len(cats)] for i in range(60)], n=60)
        b = _meta("nombre", [f"Hospital {i}" for i in range(60)], n=60)
        types = self._types(a, b)
        self.assertIn(EvidenceType.VALUE_DISJOINT, types)

    def test_disjoint_high_cardinality_is_not_a_negative(self):
        # Two 200-value columns with no overlap are not "categories";
        # we must not assert they are different concepts.
        a = _meta("x", [f"CODE-{i}" for i in range(200)])
        b = _meta("y", [f"OTHER-{i}" for i in range(200)])
        self.assertEqual(self._types(a, b), [])

    def test_partial_overlap_enums_are_dimensional_not_identity(self):
        """Two enum columns partially overlapping: still not identity.

        They are low-cardinality categorical columns, so the dimension
        guard fires — sharing a few enum labels is not evidence they
        model the same entity.
        """
        cats = ["General", "Comarcal", "Pediatrica", "Traumatologia",
                "Neurologia", "Cardiologia", "Nefrologia", "Urologia"]
        cats2 = ["General", "Comarcal", "Quirurgica", "Oftalmologia",
                 "Urologia", "Dermatologia", "Endocrinologia", "Reumatologia"]
        a = _meta("tipo", [cats[i % len(cats)] for i in range(60)], n=60)
        b = _meta("tipo2", [cats2[i % len(cats2)] for i in range(60)], n=60)
        evs = list(self.w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].evidence_type, EvidenceType.VALUE_DISJOINT)
        self.assertEqual(evs[0].extras["reason"], "shared_dimension_not_identity")

    # ---- integration with promotion ------------------------------------

    def test_value_overlap_is_strong_evidence(self):
        from mesh_silos.core import STRONG_EVIDENCE
        self.assertIn(EvidenceType.VALUE_OVERLAP, STRONG_EVIDENCE)

    def test_value_disjoint_is_negative_evidence(self):
        from mesh_silos.core import NEGATIVE_EVIDENCE
        self.assertIn(EvidenceType.VALUE_DISJOINT, NEGATIVE_EVIDENCE)

    def test_worker_is_registered_in_default_pipeline(self):
        from mesh_silos.matching.orchestrator import DEFAULT_WORKERS
        self.assertIn(ValueOverlapWorker, DEFAULT_WORKERS)


    def test_disjoint_identifier_populations_are_vetoed(self):
        """Two identifier columns sharing zero values are disjoint populations.

        This is the MATCH-level false positive the worker existed to
        fix. IdentifierWorker promotes two columns purely because both
        profile as the same CType, never checking a shared value, so a
        managers-email column used to MATCH every customer email column
        with zero overlap in either direction.

        The dimension guard cannot reach it: high-cardinality identifier
        columns have density 1.0, so they are never dimensions.
        """
        a = _meta("manager_email",
                  [f"manager.{i}@bank.example" for i in range(20)],
                  n=20, ctype=CType.EMAIL)
        b = _meta("customer_email",
                  [f"cliente.{i}@crm.example" for i in range(60)],
                  n=60, ctype=CType.EMAIL)
        evs = list(self.w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].evidence_type, EvidenceType.VALUE_DISJOINT)
        self.assertEqual(evs[0].extras["reason"],
                         "disjoint_identifier_populations")

    def test_identifiers_sharing_one_value_survive(self):
        """A subset silo still overlaps and must NOT be vetoed.

        Requiring exact zero is deliberate: a crosswalk covering only
        some customers shares a few identifiers, and that pair is
        exactly the case a reviewer needs to see.
        """
        shared_vals = ["12345678A", "23456789B"]
        a = _meta("nif_a", shared_vals + ["34567890C", "45678901D",
                                          "56789012E", "67890123F",
                                          "78901234G", "89012345H"],
                  n=60, ctype=CType.NIF_ES)
        b = _meta("nif_b", shared_vals + ["11111111J", "22222222K",
                                          "33333333L", "44444444M",
                                          "55555555N", "66666666P"],
                  n=60, ctype=CType.NIF_ES)
        self.assertNotIn(EvidenceType.VALUE_DISJOINT,
                         self._types(a, b))

    def test_dimension_guard_is_unbounded_by_jaccard(self):
        """Two lookups overlapping fully stay vetoed.

        The guard and the match threshold answer different questions: a
        dimension overlap is structurally uninformative at ANY
        magnitude, so it must not be bounded by the match threshold.
        """
        a = _meta("branch_country", ["ES"] * 60, n=60)
        b = _meta("customer_country", ["ES"] * 60, n=60)
        evs = list(self.w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].evidence_type, EvidenceType.VALUE_DISJOINT)
        self.assertEqual(evs[0].extras["reason"],
                         "shared_dimension_not_identity")


    def test_shared_values_are_not_written_verbatim(self):
        """v0.7.3: weave.json must not carry personal data.

    The evidence extras used to include the matched values themselves,
    which meant a crosswalk artefact shipped raw email addresses and
    national IDs. MESH_SILOS exists so that personal data does not have to be
    copied into a new system; writing it into the artefact it produces
    contradicted that. A digest still lets two runs prove they saw the
    same value.
        """
        # 4 shared values out of 12 distinct each side -> Jaccard 4/12 =
        # 0.33, comfortably above the 0.30 MATCH threshold, so the worker
        # actually emits VALUE_OVERLAP and the assertions have something
        # to inspect.
        shared_ids = ["12345678A", "23456789B", "34567890C", "45678901D"]
        a = _meta("dni",
                  shared_ids + ["56789012E", "67890123F", "78901234G",
                                "89012345H"],
                  n=60, ctype=CType.NIF_ES)
        b = _meta("nif",
                  shared_ids + ["00000000X", "11111111Y", "22222222Z",
                                "33333333W"],
                  n=60, ctype=CType.NIF_ES)
        evs = list(self.w.evidence(a, b))
        self.assertEqual(len(evs), 1)
        blob = repr(evs[0].extras)
        for secret in ("12345678A", "23456789B", "34567890C"):
            self.assertNotIn(secret, blob,
                             f"raw value {secret!r} leaked into the "
                             f"evidence extras: {evs[0].extras}")
        self.assertNotIn("examples", evs[0].extras)
        digests = evs[0].extras["shared_digests"]
        self.assertEqual(len(digests), 3)
        self.assertTrue(all(len(d) == 16 for d in digests))

    def test_digest_is_stable_and_salted(self):
        from mesh_silos.matching.workers.value_overlap_worker import _value_digest
        import os
        first = _value_digest("abc")
        self.assertEqual(first, _value_digest("abc"))
        self.assertNotEqual(first, _value_digest("abd"))
        old = os.environ.get("MESH_DIGEST_SALT")
        try:
            os.environ["MESH_DIGEST_SALT"] = "another-install"
            self.assertNotEqual(first, _value_digest("abc"))
        finally:
            if old is None:
                os.environ.pop("MESH_DIGEST_SALT", None)
            else:
                os.environ["MESH_DIGEST_SALT"] = old


if __name__ == "__main__":
    unittest.main()