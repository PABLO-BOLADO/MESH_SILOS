"""The Art. 9 / payroll control is COLUMN-level, not pair-level.

P0 regression guard for a second compliance channel, left open by the
artefact-level fix in ``tests/unit/test_export_art9_exclusion.py``.

That file closed the *export* leak: ``cmd_export`` handed unfiltered pairs
to its writers, so ``REDUCED`` / ``EXCLUDED`` pairs reached
``id_crosswalk.csv``, ``map.html`` and the rest. Its own
``TestResidualChannel`` then recorded, correctly at the time, that the
underlying guard was self-pair only: ``orchestrator.py`` step 3b installed
``gdpr_art9_guard`` / ``payroll_guard`` evidence on a *(ref, ref)* pair, so
a cross-pair between two different protected columns was an ordinary pair
with ordinary evidence and promoted normally.

Measured on the multi-vertical fixture before this guard existed:

* ``episodios.diagnostico_principal`` <-> ``diagnostico_secundario`` —
  two *different* Art. 9 columns — reached **MATCH** on
  ``VALUE_OVERLAP`` + ``DISTRIBUTION``.
* Four ``rrhh.nomina_bruta`` cross-pairs reached **CANDIDATE_LIKELY**
  against ``polizas.prima_anual_eur``, ``banco_es.ingresos_mensuales``,
  ``asegurados.prima_total_2024`` and ``episodios.coste_euros`` — a payroll
  column linked to an insurance premium, a bank income, a claim total and a
  hospital cost. Exactly the linkage a DPO refuses.

The fixture is **not mocked**: the six real silos of the multi-vertical
fixture (SQLite / CSV / JSON / Parquet) plus a real ``rrhh.csv`` are run
through the real orchestrator. The protections are produced by the real
profiler (``pii_for`` over the column's sampled values), and the block is
produced by the real guard. Every test below reads the promotion the
orchestrator actually computed.

The non-vacuity property matters more here than anywhere else in this
suite: a test that asserts "this pair is not promoted" passes trivially if
the pair was never matchable. So every blocked pair is additionally checked
to have been **promotable** before the guard ran — see
:func:`promotion_without_guards` — and the fixture as a whole is checked to
still produce plenty of promoted pairs elsewhere.

Art. 9 and payroll remain two different controls and this file pins the
distinction: Art. 9 is ``REDUCED`` (present in the evidence graph for the
auditor, never promoted), payroll is ``EXCLUDED``. They are not collapsed
into one promotion value.
"""

from __future__ import annotations

import csv
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("SILOS_ALLOW_NETWORK", "1")
os.environ.setdefault("SILOS_API_SECRET", "dev-secret")

import silos_mesh.connectors  # noqa: F401,E402
import silos_mesh.connectors.csv_connector  # noqa: F401,E402
import silos_mesh.connectors.json_connector  # noqa: F401,E402
import silos_mesh.connectors.parquet_connector  # noqa: F401,E402
import silos_mesh.connectors.sqlite_connector  # noqa: F401,E402

from silos_mesh.connectors import open_silo  # noqa: E402
from silos_mesh.core import (  # noqa: E402
    PII,
    CandidatePair,
    CType,
    EvidenceType,
)
from silos_mesh.matching import weave  # noqa: E402
from silos_mesh.matching.orchestrator import (  # noqa: E402
    ART9_GUARD_WORKER,
    PAYROLL_GUARD_WORKER,
)
from silos_mesh.outputs import write_candidates_json  # noqa: E402
from silos_mesh.profilers.pii import pii_for  # noqa: E402
from silos_mesh.profilers.stats import signature_from_values  # noqa: E402

PROMOTED = ("MATCH", "CANDIDATE_LIKELY")

#: The two different Art. 9 columns the measured MATCH joined: same silo,
#: different names. That is the whole point — a self-pair-only guard cannot
#: see this pair at all.
ART9_PAIR = ("episodios", "diagnostico_principal",
             "episodios", "diagnostico_secundario")

#: The payroll column whose cross-pairs reached CANDIDATE_LIKELY.
PAYROLL_COLUMN = "nomina_bruta"


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def promotion_without_guards(pair: CandidatePair) -> str:
    """The promotion this pair would have had before the column-level guard.

    Recomputes ``CandidatePair.promotion`` with the two guards' evidence
    removed. If this is not a promoted value, then the guard did not close
    anything for that pair and an assertion that it is now blocked proves
    nothing. This is what makes the tests below non-vacuous.
    """
    stripped = tuple(
        e for e in pair.evidence
        if e.worker_id not in (ART9_GUARD_WORKER, PAYROLL_GUARD_WORKER)
    )
    return CandidatePair(pair.left, pair.right, stripped).promotion


def guard_evidence(pair: CandidatePair) -> list:
    return [
        e for e in pair.evidence
        if e.worker_id in (ART9_GUARD_WORKER, PAYROLL_GUARD_WORKER)
    ]


def write_rrhh(path: Path, n: int = 40) -> None:
    """A real HR silo on disk.

    ``empleado_id`` deliberately carries the banks' customer key, which is
    how a real HR system gets linked: the payroll export is keyed off the
    banking customer id. ``nomina_bruta`` holds gross-salary amounts in the
    same band as the banks' ``ingresos_mensuales`` and the insurers'
    premiums, which is what makes it a plausible candidate pair — and is
    precisely the pairing that must not be promoted.
    """
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["empleado_id", "dni", "nombre", PAYROLL_COLUMN,
                    "orientacion_sexual"])
        for i in range(1, n + 1):
            w.writerow([
                1000 + i,
                f"1234567{i % 10}{chr(65 + i % 26)}",
                f"Persona Numero {i}",
                round(900 + (i * 13.37) % 8600, 2),
                "heterosexual",
            ])


def _weave_fixture() -> dict:
    """Build the fixture and weave it once; memoised for the whole module.

    The weave over seven silos is the slow part, so the promoted-pair
    baseline is asserted once rather than per test class.
    """
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    from tests.fixtures.multi_vertical.build_fixture import build

    build(root)
    write_rrhh(root / "rrhh.csv")

    silos = [
        open_silo(f"sqlite:{root / 'banco_es.sqlite'}", name="banco_es"),
        open_silo(f"sqlite:{root / 'banco_pt.sqlite'}", name="banco_pt"),
        open_silo(f"csv:{root / 'polizas.csv'}", name="polizas"),
        open_silo(f"json:{root / 'asegurados.json'}", name="asegurados"),
        open_silo(f"sqlite:{root / 'salud_publica.sqlite'}", name="salud_publica"),
        open_silo(f"parquet:{root / 'episodios_hospital.parquet'}", name="episodios"),
        open_silo(f"csv:{root / 'rrhh.csv'}", name="rrhh"),
    ]
    try:
        graph = weave(silos, with_llm=False)
    finally:
        for s in silos:
            s.close()

    by = graph.by_promotion()
    return {
        "root": root,
        "tmp": tmp,
        "graph": graph,
        "by": by,
        "counts": {k: len(v) for k, v in by.items()},
    }


_CACHE: dict = {}


def fixture() -> dict:
    if "data" not in _CACHE:
        _CACHE["data"] = _weave_fixture()
    return _CACHE["data"]


def tearDownModule() -> None:
    data = _CACHE.pop("data", None)
    if data is not None:
        data["tmp"].cleanup()


class _Fixture(unittest.TestCase):
    """Base class: one real weave, shared by every test below."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.fx = fixture()
        cls.graph = cls.fx["graph"]
        cls.by = cls.fx["by"]
        cls.pairs = list(cls.graph.all_pairs())

    def pairs_touching(self, silo: str, column: str) -> list[CandidatePair]:
        return [
            p for p in self.pairs
            if (p.left.silo == silo and p.left.column == column)
            or (p.right.silo == silo and p.right.column == column)
        ]

    def find(self, silo_a: str, col_a: str, silo_b: str, col_b: str):
        for p in self.pairs:
            if (p.left.silo, p.left.column) == (silo_a, col_a) and \
               (p.right.silo, p.right.column) == (silo_b, col_b):
                return p
            if (p.left.silo, p.left.column) == (silo_b, col_b) and \
               (p.right.silo, p.right.column) == (silo_a, col_a):
                return p
        return None


# ---------------------------------------------------------------------------
# 0. The classification is genuine, not asserted by this file.
# ---------------------------------------------------------------------------


class TestClassificationIsGenuine(_Fixture):
    """Re-derive the protection from the real data with the real profiler.

    If these fail, every other test in the file is asserting a block on a
    column that was never actually special-category or payroll, and the
    "fix" would be a tautology.
    """

    def _profile(self, uri: str, silo: str, column: str):
        c = open_silo(uri, name=silo)
        try:
            values = list(c.values(Path(uri.split(":", 1)[1]).stem, column))
        finally:
            c.close()
        sig = signature_from_values(values)
        return sig, pii_for(sig.ctype, column)

    def test_diagnostico_principal_is_genuinely_art9(self):
        sig, pii = self._profile(
            f"parquet:{self.fx['root'] / 'episodios_hospital.parquet'}",
            "episodios", "diagnostico_principal",
        )
        self.assertEqual(
            pii, PII.SPECIAL,
            f"profiler did not classify diagnostico_principal as Art. 9 "
            f"(ctype={sig.ctype}, pii={pii})",
        )
        # Header alone is never enough for SPECIAL (pii_for's contract),
        # so the content type must be one of the three text-ish types.
        self.assertIn(
            sig.ctype, (CType.FREE_TEXT, CType.NAME, CType.UNKNOWN),
            f"Art. 9 fired on a non-text column type {sig.ctype}; the header "
            f"alone cannot classify — content must contribute",
        )

    def test_diagnostico_secundario_is_genuinely_art9(self):
        _, pii = self._profile(
            f"parquet:{self.fx['root'] / 'episodios_hospital.parquet'}",
            "episodios", "diagnostico_secundario",
        )
        self.assertEqual(pii, PII.SPECIAL)

    def test_nomina_bruta_is_genuinely_payroll(self):
        sig, pii = self._profile(
            f"csv:{self.fx['root'] / 'rrhh.csv'}", "rrhh", PAYROLL_COLUMN,
        )
        self.assertEqual(
            pii, PII.PAYROLL,
            f"profiler did not classify nomina_bruta as payroll "
            f"(ctype={sig.ctype}, pii={pii})",
        )

    def test_the_two_columns_are_different_columns(self):
        """A self-pair guard cannot catch a pair of two distinct columns."""
        self.assertNotEqual(ART9_PAIR[1], ART9_PAIR[3])
        pair = self.find(*ART9_PAIR)
        self.assertIsNotNone(pair, "measured Art. 9 cross-pair does not exist")
        self.assertNotEqual(pair.left.column, pair.right.column)


# ---------------------------------------------------------------------------
# 1. The measured Art. 9 cross-pair is blocked — and was matchable.
# ---------------------------------------------------------------------------


class TestArt9CrossPairIsBlocked(_Fixture):

    def test_the_measured_pair_no_longer_promotes(self):
        pair = self.find(*ART9_PAIR)
        self.assertIsNotNone(pair)
        self.assertNotIn(
            pair.promotion, PROMOTED,
            f"Art. 9 cross-pair {pair.left.column} <-> {pair.right.column} "
            f"still promotes as {pair.promotion}",
        )
        self.assertEqual(pair.promotion, "REDUCED")

    def test_it_would_otherwise_have_been_a_match(self):
        """Non-vacuity: the guard is what blocks it, not a weak pair."""
        pair = self.find(*ART9_PAIR)
        self.assertEqual(
            promotion_without_guards(pair), "MATCH",
            "fixture drifted: the Art. 9 cross-pair is no longer matchable, "
            "so the blocking assertion proves nothing",
        )

    def test_the_block_is_attributable_to_the_art9_guard(self):
        pair = self.find(*ART9_PAIR)
        evs = guard_evidence(pair)
        self.assertTrue(evs, "no guard evidence on the blocked pair")
        special = [e for e in evs if e.evidence_type == EvidenceType.SPECIAL]
        self.assertTrue(special, f"no SPECIAL evidence: {evs}")
        self.assertTrue(
            all(e.worker_id == ART9_GUARD_WORKER for e in special),
            f"Art. 9 block attributed to the wrong worker: "
            f"{[e.worker_id for e in special]}",
        )
        for e in special:
            self.assertIn("diagnostico", e.rationale)

    def test_worker_evidence_is_shadowed_not_deleted(self):
        """The DPO must still see why the pair looked matchable."""
        pair = self.find(*ART9_PAIR)
        types = {e.evidence_type for e in pair.evidence}
        self.assertIn(EvidenceType.VALUE_OVERLAP, types)
        self.assertIn(EvidenceType.SPECIAL, types)

    def test_no_promoted_pair_anywhere_touches_an_art9_column(self):
        """The sweep: every promoted pair, every silo, both fixtures' rules."""
        offenders = [
            f"{p.left.silo}.{p.left.column} <-> {p.right.silo}.{p.right.column}"
            for promo in PROMOTED
            for p in self.by.get(promo, [])
            if {ART9_PAIR[1], ART9_PAIR[3]} & {p.left.column, p.right.column}
        ]
        self.assertEqual(offenders, [], f"Art. 9 column reached promotion: {offenders}")

    def test_art9_columns_are_still_reduced_not_dropped(self):
        """REDUCED, not absent: the auditor can see what was withheld."""
        touched = self.pairs_touching("episodios", ART9_PAIR[1])
        self.assertTrue(touched)
        self.assertTrue(all(p.promotion in ("REDUCED", "EXCLUDED") for p in touched))


# ---------------------------------------------------------------------------
# 2. The measured payroll cross-pairs are blocked.
# ---------------------------------------------------------------------------


class TestPayrollCrossPairsAreBlocked(_Fixture):

    def test_every_nomina_bruta_pair_is_excluded(self):
        pairs = self.pairs_touching("rrhh", PAYROLL_COLUMN)
        self.assertTrue(pairs, "fixture produced no nomina_bruta pair")
        promoted = [
            f"{p.left.silo}.{p.left.column} <-> {p.right.silo}.{p.right.column}"
            for p in pairs if p.promotion in PROMOTED
        ]
        self.assertEqual(promoted, [], f"payroll column reached promotion: {promoted}")

    def test_the_four_measured_partners_are_blocked(self):
        """The partners measured before the guard existed."""
        for silo, column in (
            ("polizas", "prima_anual_eur"),
            ("banco_es", "ingresos_mensuales"),
            ("asegurados", "prima_total_2024"),
            ("episodios", "coste_euros"),
        ):
            pair = self.find(silo, column, "rrhh", PAYROLL_COLUMN)
            self.assertIsNotNone(pair, f"{silo}.{column} <-> nomina_bruta missing")
            self.assertNotIn(pair.promotion, PROMOTED, f"{silo}.{column}")
            self.assertEqual(pair.promotion, "EXCLUDED")

    def test_they_would_otherwise_have_been_candidate_likely(self):
        """Non-vacuity for the payroll channel."""
        partners = [
            self.find(s, c, "rrhh", PAYROLL_COLUMN)
            for s, c in (
                ("polizas", "prima_anual_eur"),
                ("banco_es", "ingresos_mensuales"),
                ("asegurados", "prima_total_2024"),
                ("episodios", "coste_euros"),
            )
        ]
        before = {promotion_without_guards(p) for p in partners}
        self.assertEqual(
            before, {"CANDIDATE_LIKELY"},
            f"fixture drifted: payroll cross-pairs no longer candidate-like "
            f"(got {before}), so the blocking assertion proves nothing",
        )

    def test_the_block_is_attributable_to_the_payroll_guard(self):
        pair = self.find("banco_es", "ingresos_mensuales", "rrhh", PAYROLL_COLUMN)
        evs = [e for e in guard_evidence(pair)
               if e.evidence_type == EvidenceType.EXCLUSION]
        self.assertTrue(evs, f"no EXCLUSION evidence on {pair.left.column}")
        self.assertTrue(all(e.worker_id == PAYROLL_GUARD_WORKER for e in evs))
        self.assertTrue(any(PAYROLL_COLUMN in e.rationale for e in evs))

    def test_guard_rationale_leaks_no_row_values(self):
        """Rationales name headers only — the other half of the P0 fix."""
        from silos_mesh.core import EvidenceType as ET

        for e in self.graph.audit_log():
            if e.worker_id in (ART9_GUARD_WORKER, PAYROLL_GUARD_WORKER):
                self.assertNotIn("Persona Numero", e.rationale)
                self.assertNotIn("heterosexual", e.rationale)
                self.assertIn(ET.EXCLUSION if e.worker_id == PAYROLL_GUARD_WORKER
                              else ET.SPECIAL, {e.evidence_type})


# ---------------------------------------------------------------------------
# 3. Art. 9 and payroll are two controls, not one.
# ---------------------------------------------------------------------------


class TestArt9AndPayrollStayDistinct(_Fixture):
    """Collapsing both to one promotion value would lose the distinction
    the master prompt draws: Art. 9 is present-but-blocked (``REDUCED``),
    payroll is removed (``EXCLUDED``)."""

    def test_art9_is_reduced_and_payroll_is_excluded(self):
        art9 = self.find(*ART9_PAIR)
        payroll = self.find("banco_es", "ingresos_mensuales", "rrhh", PAYROLL_COLUMN)
        self.assertEqual(art9.promotion, "REDUCED")
        self.assertEqual(payroll.promotion, "EXCLUDED")
        self.assertNotEqual(art9.promotion, payroll.promotion)

    def test_evidence_types_differ_too(self):
        art9 = self.find(*ART9_PAIR)
        payroll = self.find("banco_es", "ingresos_mensuales", "rrhh", PAYROLL_COLUMN)
        self.assertIn(EvidenceType.SPECIAL, {e.evidence_type for e in art9.evidence})
        self.assertNotIn(EvidenceType.EXCLUSION, {e.evidence_type for e in art9.evidence})
        self.assertIn(EvidenceType.EXCLUSION, {e.evidence_type for e in payroll.evidence})
        self.assertNotIn(EvidenceType.SPECIAL, {e.evidence_type for e in payroll.evidence})

    def test_payroll_side_wins_when_a_pair_has_one_of_each(self):
        """The stricter control wins, and the pair is EXCLUDED not REDUCED."""
        pair = self.find("rrhh", PAYROLL_COLUMN, "rrhh", "orientacion_sexual")
        self.assertIsNotNone(pair, "payroll+Art.9 pair missing from fixture")
        self.assertEqual(pair.promotion, "EXCLUDED")

    def test_both_classes_stay_out_of_the_promoted_set(self):
        for promo in PROMOTED:
            for p in self.by.get(promo, []):
                self.assertNotIn(p.promotion, ("REDUCED", "EXCLUDED"))


# ---------------------------------------------------------------------------
# 4. The cost of the rule, measured.
# ---------------------------------------------------------------------------


class TestRuleIsNotTooBroad(_Fixture):
    """A control this broad could easily discard legitimate matches, which
    is its own kind of damage. The multi-vertical fixture must keep almost
    all of its promoted pairs, and ``synthetic_bank`` — which has no
    payroll and no Art. 9 column at all — must be completely untouched."""

    def test_multi_vertical_keeps_its_promoted_pairs(self):
        counts = self.fx["counts"]
        self.assertGreaterEqual(
            counts.get("MATCH", 0) + counts.get("CANDIDATE_LIKELY", 0), 50,
            f"promoted pairs collapsed to {counts}",
        )

    def test_every_promoted_pair_is_explained_by_the_measured_defects(self):
        """Exact accounting: the only promoted pairs the guard removed are
        the protected-side ones. Nothing else moved."""
        blocked = [p for p in self.pairs
                   if promotion_without_guards(p) in PROMOTED
                   and p.promotion not in PROMOTED]
        art9_or_payroll = {
            "diagnostico_principal", "diagnostico_secundario",
            "orientacion_sexual", PAYROLL_COLUMN,
        }
        for p in blocked:
            self.assertTrue(
                {p.left.column, p.right.column} & art9_or_payroll,
                f"guard demoted an unprotected pair: "
                f"{p.left.silo}.{p.left.column} <-> "
                f"{p.right.silo}.{p.right.column}",
            )

    def test_synthetic_bank_is_untouched(self):
        """The stated baseline: 23 MATCH / 5 CANDIDATE_LIKELY. That fixture
        has no payroll and no Art. 9 column, so a column-level guard over
        the profiler's own verdict must cost it exactly nothing."""
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        try:
            from tests.fixtures.synthetic_bank.build_fixture import build

            build(root)
            silos = [
                open_silo(str(root / "customers_es.sqlite"), name="customers_es"),
                open_silo(str(root / "customers_pt.sqlite"), name="customers_pt"),
                open_silo(str(root / "crm_export.csv"), name="crm_export"),
                open_silo(str(root / "kyc_records.json"), name="kyc_records"),
                open_silo(str(root / "accounts.parquet"), name="accounts"),
                open_silo(str(root / "branches.csv"), name="branches"),
            ]
            try:
                graph = weave(silos, with_llm=False)
            finally:
                for s in silos:
                    s.close()
            by = graph.by_promotion()
            self.assertEqual(
                (len(by.get("MATCH", [])), len(by.get("CANDIDATE_LIKELY", []))),
                (23, 5),
                "the column-level guard changed synthetic_bank; the baseline "
                "is 23 MATCH / 5 CANDIDATE_LIKELY and the rule must not touch "
                "a fixture with no protected column",
            )
        finally:
            tmp.cleanup()


# ---------------------------------------------------------------------------
# 5. Downstream: a blocked pair cannot reach an artefact.
# ---------------------------------------------------------------------------


class TestBlockedPairsDoNotReachArtefacts(_Fixture):

    def test_exported_weave_carries_no_protected_column(self):
        weave_path = self.fx["root"] / "weave_guard.json"
        write_candidates_json(self.graph, weave_path)
        import json

        payload = json.loads(weave_path.read_text(encoding="utf-8"))
        promoted_rows = [
            raw
            for promo in PROMOTED
            for raw in payload["by_promotion"].get(promo, [])
        ]
        blob = json.dumps(promoted_rows)
        for col in (ART9_PAIR[1], ART9_PAIR[3], PAYROLL_COLUMN, "orientacion_sexual"):
            self.assertNotIn(col, blob, f"{col} reached a promoted artefact row")

    def test_weave_json_still_records_what_was_withheld(self):
        import json

        weave_path = self.fx["root"] / "weave_guard2.json"
        write_candidates_json(self.graph, weave_path)
        payload = json.loads(weave_path.read_text(encoding="utf-8"))
        self.assertTrue(payload["by_promotion"].get("REDUCED"))
        self.assertTrue(payload["by_promotion"].get("EXCLUDED"))


# ---------------------------------------------------------------------------
# 6. The guard must survive the signature cache.
# ---------------------------------------------------------------------------


class TestGuardSurvivesTheSignatureCache(_Fixture):
    """``OrchestratorConfig(cache_path=...)`` replaces every signature with
    a cached one. If the cache dropped ``DistSignature.pii``, a cached run
    would see every column as ``PII.NONE`` and the guard would silently not
    fire — the control would exist only on a cold run."""

    def test_cached_weave_still_blocks_the_art9_cross_pair(self):
        from silos_mesh.matching.orchestrator import OrchestratorConfig

        cfg = OrchestratorConfig(
            cache_path=self.fx["root"] / "sigcache.sqlite",
            use_cache=True,
        )
        root = self.fx["root"]
        uris = [
            ("banco_es", f"sqlite:{root / 'banco_es.sqlite'}"),
            ("banco_pt", f"sqlite:{root / 'banco_pt.sqlite'}"),
            ("polizas", f"csv:{root / 'polizas.csv'}"),
            ("asegurados", f"json:{root / 'asegurados.json'}"),
            ("salud_publica", f"sqlite:{root / 'salud_publica.sqlite'}"),
            ("episodios", f"parquet:{root / 'episodios_hospital.parquet'}"),
            ("rrhh", f"csv:{root / 'rrhh.csv'}"),
        ]

        def run() -> dict:
            silos = [open_silo(uri, name=name) for name, uri in uris]
            try:
                return weave(silos, config=cfg, with_llm=False).by_promotion()
            finally:
                for s in silos:
                    s.close()

        cold, warm = run(), run()

        art9 = ("diagnostico_principal", "diagnostico_secundario")
        for by, label in ((cold, "cold"), (warm, "warm")):
            payroll = [
                p for pairs in by.values() for p in pairs
                if p.left.column == PAYROLL_COLUMN or p.right.column == PAYROLL_COLUMN
            ]
            self.assertTrue(payroll, f"{label} run produced no payroll pair")
            # Non-vacuity: the fixture must actually contain promotable
            # payroll and Art. 9 cross-pairs for the guard to block, or
            # "nothing promoted" is trivially true on it.
            self.assertTrue(
                any(promotion_without_guards(p) in PROMOTED for p in payroll),
                f"{label} run has no promotable payroll pair; this test "
                f"would pass even with the guard removed",
            )
            self.assertFalse(
                [p for p in payroll if p.promotion in PROMOTED],
                f"{label} cached run promoted a payroll column: the cache "
                f"dropped DistSignature.pii and the guard did not fire",
            )
            cross = [
                p for pairs in by.values() for p in pairs
                if {p.left.column, p.right.column} == set(art9)
            ]
            self.assertTrue(cross, f"{label} run lost the Art. 9 cross-pair")
            self.assertFalse(
                [p for p in cross if p.promotion in PROMOTED],
                f"{label} cached run promoted the Art. 9 cross-pair",
            )


if __name__ == "__main__":
    unittest.main()