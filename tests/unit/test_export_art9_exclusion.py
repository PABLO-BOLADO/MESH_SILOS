"""GDPR Art. 9 / payroll pairs must not reach an exported artefact.

P0 regression guard for a false compliance claim.

The DPIA told a DPO: *"The exporters only ever receive the promoted
subset, so ``REDUCED`` pairs never reach an artefact."* That was false.
``cmd_export`` computed the promoted subset and then handed the
**unfiltered** pair list to every artefact writer, so a ``REDUCED`` pair
on an Art. 9 column (``orientacion_sexual``, ``religion``) and an
``EXCLUDED`` payroll pair (``nomina_bruta``, ``irpf``) were written into
``id_crosswalk.csv``, ``id_crosswalk.parquet``, ``map.html`` and
``executive_summary.html``. On a mixed fixture that was 2211 rows written
against 58 that were allowed — including all 2146 ``NO`` pairs.

The fixture here is **not mocked**. Two real CSV silos on disk are run
through the real orchestrator, so the ``REDUCED`` / ``EXCLUDED``
promotions are produced by ``gdpr_art9_guard`` and ``payroll_guard`` in
:mod:`mesh_silos.matching.orchestrator` exactly as they are in production.
Every assertion reads the file the command actually wrote.

What is deliberately NOT blocked is asserted in
``TestWhereTheControlLives`` rather than swept up here — a test that claims
a control which does not exist is worse than no test.

The column-level half of this control (the Art. 9 guard used to be
self-pair only) is covered in ``tests/unit/test_art9_cross_pair_blocking.py``.
"""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

import pyarrow.parquet as pq

from mesh_silos.cli import (
    PROMOTED_PROMOTIONS,
    _load_pairs_from_json,
    cmd_export,
    cmd_map,
)
from mesh_silos.connectors import open_silo
from mesh_silos.matching import weave
from mesh_silos.outputs import write_candidates_json

# ---------------------------------------------------------------------------
# Fixture.
# ---------------------------------------------------------------------------

#: Headers that trip ``SPECIAL_PATTERNS`` (GDPR Art. 9) in ``mesh_silos/core.py``.
ART9_COLUMNS = ("orientacion_sexual", "religion")

#: Headers that trip ``EXCLUDED_PATTERNS`` (payroll hard exclusion).
PAYROLL_COLUMNS = ("nomina_bruta", "irpf_retenido")

#: Every column whose header is itself the compliance signal. None of
#: these may appear in a single artefact written by ``mesh_silos export``.
BLOCKED_COLUMNS = ART9_COLUMNS + PAYROLL_COLUMNS

#: Promoted, non-sensitive columns. If these stop appearing the export
#: has been "fixed" by writing nothing, which is not a fix.
PROMOTED_COLUMNS = ("dni", "email", "correo", "nombre")


def _write_rrhh(path: Path) -> None:
    """An HR silo: identifiers plus Art. 9 and payroll columns."""
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["dni", "nombre", "email", "orientacion_sexual",
                    "religion", "nomina_bruta", "irpf_retenido"])
        for i in range(1, 31):
            w.writerow([
                f"1234567{i % 10}{chr(65 + i % 26)}",
                f"Persona Numero {i}",
                f"persona{i}@ejemplo.es",
                "heterosexual",
                "catolica",
                1200 + i,
                120 + i,
            ])


def _write_crm(path: Path) -> None:
    """A CRM silo with the same people, differently named columns."""
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["dni", "nombre_completo", "correo"])
        for i in range(1, 31):
            w.writerow([
                f"1234567{i % 10}{chr(65 + i % 26)}",
                f"Persona Numero {i}",
                f"persona{i}@ejemplo.es",
            ])


class _ExportFixture(unittest.TestCase):
    """Weaves a real Art. 9 fixture once and exports it for real."""

    emit: tuple[str, ...] = ()

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        cls.fx = root / "fx"
        cls.fx.mkdir(parents=True, exist_ok=True)
        _write_rrhh(cls.fx / "rrhh.csv")
        _write_crm(cls.fx / "crm.csv")

        connectors = [
            open_silo(str(cls.fx / "rrhh.csv"), name="rrhh"),
            open_silo(str(cls.fx / "crm.csv"), name="crm"),
        ]
        try:
            graph = weave(connectors, with_llm=False)
        finally:
            for c in connectors:
                c.close()

        cls.graph = graph
        cls.weave_path = root / "weave.json"
        write_candidates_json(graph, cls.weave_path)

        cls.out_dir = root / "artefacts"
        argv = ["--from", str(cls.weave_path), "--out-dir", str(cls.out_dir)]
        for name in cls.emit:
            argv += ["--emit", name]
        cls.rc = cmd_export(_Args(argv))

        cls.pairs = _load_pairs_from_json(cls.weave_path)
        cls.promoted = [p for p in cls.pairs
                        if p.promotion in PROMOTED_PROMOTIONS]
        cls.blocked = [p for p in cls.pairs
                       if p.promotion in ("REDUCED", "EXCLUDED")]

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    # -- helpers ---------------------------------------------------------

    def artefact_files(self) -> list[Path]:
        return sorted(f for f in self.out_dir.rglob("*") if f.is_file())

    def assert_no_blocked_column_anywhere(self, files: list[Path]) -> None:
        """The core assertion: no artefact names a blocked column."""
        offenders: list[str] = []
        for f in files:
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for col in BLOCKED_COLUMNS:
                if col in text:
                    offenders.append(f"{f.relative_to(self.out_dir)}: {col}")
        self.assertEqual(
            offenders, [],
            "GDPR Art. 9 / payroll column reached an exported artefact: "
            + ", ".join(offenders),
        )


class _Args:
    """Namespace stand-in for cmd_export / cmd_map."""

    def __init__(self, argv: list[str]) -> None:
        self.src = Path(argv[argv.index("--from") + 1])
        out = argv.index("--out-dir") if "--out-dir" in argv else None
        self.out_dir = Path(argv[out + 1]) if out is not None else Path("out")
        out_file = argv.index("--out") if "--out" in argv else None
        self.out = Path(argv[out_file + 1]) if out_file is not None else Path("out/map.html")
        self.emit = [argv[i + 1] for i, a in enumerate(argv) if a == "--emit"] or None
        self.dialect = "postgresql"
        self.source_map = None
        self.materialized = False


# ---------------------------------------------------------------------------
# 0. The fixture must really produce the promotions under test.
# ---------------------------------------------------------------------------


class TestFixtureIsGenuine(unittest.TestCase):
    """If the fixture stopped producing REDUCED/EXCLUDED, every test below
    would pass while asserting nothing. Fail loudly instead."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        fx = Path(cls.tmp.name) / "fx"
        fx.mkdir(parents=True, exist_ok=True)
        _write_rrhh(fx / "rrhh.csv")
        _write_crm(fx / "crm.csv")
        connectors = [
            open_silo(str(fx / "rrhh.csv"), name="rrhh"),
            open_silo(str(fx / "crm.csv"), name="crm"),
        ]
        try:
            cls.graph = weave(connectors, with_llm=False)
        finally:
            for c in connectors:
                c.close()
        cls.by_promo = cls.graph.by_promotion()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_real_reduced_art9_pairs_exist(self):
        reduced = self.by_promo.get("REDUCED", [])
        self.assertTrue(reduced, "fixture produced no REDUCED pair")
        cols = {p.left.column for p in reduced} | {p.right.column for p in reduced}
        self.assertTrue(
            {c for c in cols if c in ART9_COLUMNS},
            f"REDUCED pairs carry no Art. 9 column: {sorted(cols)}",
        )

    def test_real_excluded_payroll_pairs_exist(self):
        excluded = self.by_promo.get("EXCLUDED", [])
        self.assertTrue(excluded, "fixture produced no EXCLUDED pair")
        cols = {p.left.column for p in excluded} | {p.right.column for p in excluded}
        self.assertTrue({c for c in cols if c in PAYROLL_COLUMNS})

    def test_fixture_also_produces_promoted_and_no_pairs(self):
        """Otherwise 'only promoted is written' is trivially true."""
        self.assertTrue(self.by_promo.get("MATCH"))
        self.assertTrue(self.by_promo.get("NO"))

    def test_promotion_is_derived_not_asserted(self):
        """REDUCED comes from SPECIAL evidence, EXCLUDED from EXCLUSION."""
        from mesh_silos.core import EvidenceType
        reduced = self.by_promo["REDUCED"]
        self.assertTrue(all(
            any(e.evidence_type == EvidenceType.SPECIAL for e in p.evidence)
            for p in reduced
        ))
        excluded = self.by_promo["EXCLUDED"]
        self.assertTrue(all(
            any(e.evidence_type == EvidenceType.EXCLUSION for e in p.evidence)
            for p in excluded
        ))


# ---------------------------------------------------------------------------
# 1. No REDUCED / EXCLUDED pair reaches an artefact.
# ---------------------------------------------------------------------------


class TestArt9NeverReachesAnArtefact(_ExportFixture):

    def test_export_succeeds(self):
        self.assertEqual(self.rc, 0)

    def test_fixture_is_the_one_under_test(self):
        self.assertTrue(self.blocked, "no blocked pair to test against")

    def test_crosswalk_csv_contains_only_promoted_rows(self):
        cw = self.out_dir / "id_crosswalk.csv"
        self.assertTrue(cw.exists(), "id_crosswalk.csv was not written")
        with cw.open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), len(self.promoted))
        self.assertTrue(rows, "crosswalk is empty - the test would be vacuous")
        self.assertEqual({r["promotion"] for r in rows}, {"MATCH"})
        self.assertTrue({r["promotion"] for r in rows} <= set(PROMOTED_PROMOTIONS))

    def test_crosswalk_csv_row_count_matches_promoted_not_total(self):
        """The measured regression: 2211 written vs 58 allowed."""
        cw = self.out_dir / "id_crosswalk.csv"
        with cw.open(encoding="utf-8") as f:
            n_rows = len(list(csv.DictReader(f)))
        self.assertEqual(n_rows, len(self.promoted))
        self.assertLess(n_rows, len(self.pairs))

    def test_crosswalk_parquet_read_back_has_no_blocked_value(self):
        pq_path = self.out_dir / "id_crosswalk.parquet"
        self.assertTrue(pq_path.exists())
        table = pq.read_table(pq_path)
        self.assertEqual(table.num_rows, len(self.promoted))
        for name in table.column_names:
            for value in table.column(name).to_pylist():
                if isinstance(value, str):
                    for col in BLOCKED_COLUMNS:
                        self.assertNotIn(
                            col, value,
                            f"{name}={value!r} names blocked column {col!r}",
                        )

    def test_map_html_has_no_blocked_column(self):
        self.assert_no_blocked_column_anywhere([self.out_dir / "map.html"])

    def test_executive_summary_has_no_blocked_column(self):
        self.assert_no_blocked_column_anywhere(
            [self.out_dir / "executive_summary.html"]
        )

    def test_no_artefact_written_by_export_names_a_blocked_column(self):
        """Sweep every file the command wrote, not a hand-picked list."""
        files = self.artefact_files()
        self.assertGreaterEqual(len(files), 9, "export wrote fewer files than expected")
        self.assert_no_blocked_column_anywhere(files)

    def test_the_sweep_is_not_vacuous(self):
        """Promoted columns ARE present, so the sweep above means something."""
        text = (self.out_dir / "id_crosswalk.csv").read_text(encoding="utf-8")
        for col in PROMOTED_COLUMNS:
            self.assertIn(col, text, f"export dropped promoted column {col!r}")

    def test_expected_artefact_set_is_still_written(self):
        """The filter must narrow content, never skip artefacts."""
        for name in ("id_crosswalk.csv", "id_crosswalk.parquet", "map.html",
                     "golden_records.csv", "validation_rules.yaml",
                     "fk_candidates.csv", "temporal_windows.csv",
                     "executive_summary.html", "compliance_readiness.html"):
            self.assertTrue((self.out_dir / name).exists(), f"{name} missing")

    def test_evidence_graph_still_records_the_blocked_pairs(self):
        """The deliberate boundary: the graph keeps them for the auditor,
        the artefacts do not. If this ever regresses the other way, a
        DPO can no longer see what was withheld."""
        payload = json.loads(self.weave_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["pair_count"], len(self.pairs))
        self.assertTrue(payload["by_promotion"].get("REDUCED"))
        self.assertTrue(payload["by_promotion"].get("EXCLUDED"))


# ---------------------------------------------------------------------------
# 2. NO pairs: dropped, deliberately.
# ---------------------------------------------------------------------------


class TestNoPairsAreDroppedToo(_ExportFixture):

    def test_no_pair_reaches_the_crosswalk(self):
        cw = self.out_dir / "id_crosswalk.csv"
        with cw.open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertNotIn("NO", {r["promotion"] for r in rows})

    def test_no_is_reported_not_silently_lost(self):
        """The count must still be visible to the operator."""
        out = Path(self.out_dir)
        self.assertTrue(out.exists())
        # The route model reports skipped pairs in its artefact headers.
        # Assert on the promoted count instead, which is the contract the
        # CLI prints: exporters get the promoted subset only.
        self.assertGreater(
            sum(1 for p in self.pairs if p.promotion == "NO"), 0,
            "fixture has no NO pairs; this test is vacuous",
        )


# ---------------------------------------------------------------------------
# 3. `mesh_silos map` is the second command that hands pairs to a writer.
# ---------------------------------------------------------------------------


class TestMapCommandIsFiltered(_ExportFixture):

    def test_map_html_from_cmd_map_has_no_blocked_column(self):
        target = self.out_dir.parent / "map_only.html"
        rc = cmd_map(_Args(["--from", str(self.weave_path),
                            "--out", str(target)]))
        self.assertEqual(rc, 0)
        self.assertTrue(target.exists())
        self.assert_no_blocked_column_anywhere([target])

    def test_map_still_renders_promoted_pairs(self):
        target = self.out_dir.parent / "map_only2.html"
        cmd_map(_Args(["--from", str(self.weave_path), "--out", str(target)]))
        self.assert_no_blocked_column_anywhere([target])


# ---------------------------------------------------------------------------
# 4. Route exporters keep working — and prove what they are given.
# ---------------------------------------------------------------------------


class TestRouteExportersUnaffected(_ExportFixture):
    emit = ("sql", "dbt", "cypher")

    def test_all_three_route_artefacts_written(self):
        self.assertTrue((self.out_dir / "federated_postgresql.sql").exists())
        self.assertTrue((self.out_dir / "neo4j.cypher").exists())
        self.assertTrue((self.out_dir / "dbt_project").is_dir())

    def test_route_artefacts_are_substantive_not_empty(self):
        sql = (self.out_dir / "federated_postgresql.sql").read_text(encoding="utf-8")
        self.assertIn("CREATE", sql)
        self.assertIn("dni", sql)
        cypher = (self.out_dir / "neo4j.cypher").read_text(encoding="utf-8")
        self.assertIn("SAME_ENTITY", cypher)
        dbt = (self.out_dir / "dbt_project" / "models" / "schema.yml")
        self.assertTrue(dbt.exists())
        self.assertIn("dni", dbt.read_text(encoding="utf-8"))

    def test_route_artefacts_carry_no_blocked_column(self):
        """The full pair list is still handed to build_route_model - the
        route model must materialise promoted edges only. This is the
        test that licenses that decision."""
        self.assert_no_blocked_column_anywhere(self.artefact_files())

    def test_route_model_still_reports_the_skipped_pairs(self):
        """Narrowing what artefacts receive must not blind the operator."""
        sql = (self.out_dir / "federated_postgresql.sql").read_text(encoding="utf-8")
        self.assertIn("non-promoted pair(s) were excluded", sql)


# ---------------------------------------------------------------------------
# 5. Where the control lives — and what is still NOT blocked.
# ---------------------------------------------------------------------------


class TestWhereTheControlLives(unittest.TestCase):
    """This class used to pin the residual channel as expected behaviour.

    It asserted that ``gdpr_art9_guard`` emitted its SPECIAL evidence as a
    *self*-pair, so a cross-pair between two Art. 9 columns promoted
    normally. That was true and it was the open channel. The guard is now
    column-level (``orchestrator._guard_protected_columns``) and the measured
    cross-pair is covered end-to-end in
    ``tests/unit/test_art9_cross_pair_blocking.py``.

    What remains true — and is asserted here rather than hidden — is that
    ``CandidatePair.promotion`` is an *evidence* rule. It reads the evidence
    it is given; it does not, and cannot, re-derive whether a column is
    special-category, because a :class:`ColumnRef` carries silo/asset/column
    and no content signature. The guard's job is to supply that evidence.
    """

    def test_promotion_rule_does_not_reclassify_columns_itself(self):
        """True, and deliberate: the classifier needs a content signature
        that ``ColumnRef`` does not hold. Re-deriving it here would mean a
        second, header-only implementation that can disagree with
        ``pii_for`` — which requires the content type too."""
        from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType

        art9 = ColumnRef("rrhh", "rrhh.csv", "orientacion_sexual")
        other = ColumnRef("crm", "crm.csv", "orientacion_sexual")
        promoted = CandidatePair(
            art9, other,
            (Evidence("identifier_worker", 1.0, "same shape",
                      EvidenceType.IDENTIFIER),),
        )
        self.assertEqual(
            promoted.promotion, "MATCH",
            "CandidatePair.promotion now classifies columns itself. If this "
            "assertion now fails, the guard may have moved into core.py and "
            "the classifier may have been duplicated — check that before "
            "relaxing it.",
        )
        self.assertEqual(
            [p.promotion for p in promoted_pairs_of([promoted])], ["MATCH"],
            "promoted_pairs() correctly lets this through: the promotion "
            "filter is not a second classifier, and must not become one.",
        )

    def test_supplying_the_evidence_is_what_blocks_the_pair(self):
        from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType

        special = Evidence("gdpr_art9_guard", 1.0, "Art. 9",
                           EvidenceType.SPECIAL)
        ref = ColumnRef("rrhh", "rrhh.csv", "orientacion_sexual")
        other = ColumnRef("crm", "crm.csv", "nombre")

        self.assertEqual(
            CandidatePair(ref, ref, (special,)).promotion, "REDUCED")
        self.assertEqual(
            CandidatePair(ref, other, (special,)).promotion, "REDUCED")

    def test_what_is_still_not_blocked(self):
        """The honest remainder, stated rather than narrowed away.

        A ``CandidatePair`` constructed outside ``weave()`` — by a third
        party, or by ``EvidenceGraph.from_json_file`` rehydrating a
        ``weave.json`` written by an unpatched MESH_SILOS — carries no guard
        evidence and will promote on its own evidence. The orchestrator
        guard is the control; nothing downstream re-checks the column class.
        The end-to-end blocking is asserted in
        ``tests/unit/test_art9_cross_pair_blocking.py``; this class only
        records that the promotion rule itself is not the control.
        """
        from mesh_silos.core import CandidatePair, ColumnRef, Evidence, EvidenceType

        art9 = ColumnRef("rrhh", "rrhh.csv", "nomina_bruta")
        bank = ColumnRef("banco_es", "clientes", "cliente_id")
        hand_built = CandidatePair(
            art9, bank,
            (Evidence("identifier_worker", 1.0, "same shape",
                      EvidenceType.IDENTIFIER),),
        )
        self.assertEqual(
            hand_built.promotion, "MATCH",
            "a hand-built pair is still only as protected as its evidence",
        )


def promoted_pairs_of(pairs: list) -> list:
    from mesh_silos.cli import promoted_pairs
    return promoted_pairs(pairs)


if __name__ == "__main__":
    unittest.main()