"""The Knowledge Framework must reach a decision, not just sit on disk.

v0.7.8. The master prompt §8 says plainly: *"The orchestrator's
``FrameworkWorker`` consumes it; without it the orchestrator still
works, just with less context."* Until now no such worker existed.
The intake wrote ``framework.yml`` and nothing read it, so the
operator's captured vocabulary — which identifiers a customer is
supposed to have — changed nothing.

These tests use a realistic framework YAML and assert the worker both
fires and stays silent when it should.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from silos_mesh.connectors.base import SiloAsset
from silos_mesh.core import (
    STRONG_EVIDENCE,
    CType,
    DistSignature,
    EvidenceType,
    PII,
)
from silos_mesh.matching.workers.framework_worker import FrameworkWorker

FRAMEWORK = r"""
empresa:
  nombre: Banco Aurora
  sectores: [banca, seguros]

entidades_criticas:
  cliente:
    identificadores_esperados: [dni, cif, iban, email]
    forma_legal: 'SL|SA|S\.L\.'
  contrato:
    identificadores_esperados: [num_contrato]

procesos_negocio:
  - id: alta_cliente
    silos_implicados: [crm, core_bancario]
"""


def _meta(column: str, samples: tuple[str, ...], *,
          ctype=CType.ID_STRONG, asset: str = "tabla"):
    sil = SiloAsset(
        silo="s", name=asset, kind="table", columns=(column,))
    sig = DistSignature(
        n=len(samples), n_null=0, n_uniq_estimate=len(set(samples)),
        lang=None, pii=PII.NONE, ctype=ctype, sample_values=samples,
    )
    from silos_mesh.matching.workers.base import ColumnMeta

    return ColumnMeta(asset=sil, column=column, header=column,
                      signature=sig)


class TestFrameworkWorker(unittest.TestCase):

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.path = Path(self._td.name) / "framework.yml"
        self.path.write_text(FRAMEWORK, encoding="utf-8")
        self.w = FrameworkWorker(framework_path=self.path)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_load_status_reports_success(self):
        status = self.w.load_status()
        self.assertTrue(status["loaded"], status)
        self.assertIsNone(status["error"])

    def test_declared_identifiers_of_one_entity_produce_evidence(self):
        left = _meta("dni", ("12345678A", "23456789B", "34567890C"),
                     ctype=CType.NIF_ES)
        right = _meta("iban", ("ES00000000000000000000",
                               "ES11111111111111111111"),
                      ctype=CType.IBAN)
        evs = list(self.w.evidence(left, right))
        self.assertEqual(len(evs), 1, evs)
        self.assertEqual(evs[0].evidence_type, EvidenceType.FRAMEWORK_GUIDED)
        self.assertEqual(evs[0].extras["entity"], "cliente")
        self.assertIn("dni", evs[0].extras["left_identifiers"])
        self.assertIn("iban", evs[0].extras["right_identifiers"])

    def test_framework_guided_is_strong_evidence(self):
        self.assertIn(EvidenceType.FRAMEWORK_GUIDED, STRONG_EVIDENCE)

    def test_two_identifiers_of_the_same_column_are_not_a_crosswalk(self):
        """``dni`` vs ``dni`` is one attribute, not two spellings."""
        left = _meta("dni", ("12345678A", "23456789B"), ctype=CType.NIF_ES)
        right = _meta("dni_cliente", ("12345678A", "23456789B"),
                      ctype=CType.NIF_ES)
        self.assertEqual(list(self.w.evidence(left, right)), [])

    def test_columns_the_framework_does_not_mention_are_ignored(self):
        left = _meta("importe_anual", ("1500.00", "2300.00"),
                     ctype=CType.AMOUNT)
        right = _meta("saldo_medio", ("900.00", "1100.00"),
                      ctype=CType.AMOUNT)
        self.assertEqual(list(self.w.evidence(left, right)), [])

    def test_declared_legal_shape_yields_evidence(self):
        """A declared legal form is the operator's domain rule, so it
        carries strong evidence — but it still does not claim the two
        columns are the same attribute."""
        left = _meta("razon_social", ("Aurora Banca SL", "Delta SA"),
                     asset="clientes")
        right = _meta("denominacion", ("Gamma S.L.", "Omega SL"),
                      asset="sociedades")
        evs = list(self.w.evidence(left, right))
        self.assertEqual(len(evs), 1, evs)
        self.assertEqual(evs[0].evidence_type, EvidenceType.FRAMEWORK_GUIDED)
        # It names no entity: the form is shared, the entity is not
        # resolved to a single one.
        self.assertIsNone(evs[0].extras["entity"])

    def test_candidates_only_propose_pairs_the_framework_mentions(self):
        """The worker is only asked about columns the framework names.

        dni, email and iban are all declared identifiers of "cliente";
        importe, segmento and numero_cliente are not, so no pair
        involving them is ever proposed.
        """
        metas = [
            _meta("dni", ("1", "2"), ctype=CType.NIF_ES, asset="crm"),
            _meta("email", ("a@b.es", "c@d.es"), ctype=CType.EMAIL,
                  asset="crm"),
            _meta("importe", ("1.0", "2.0"), ctype=CType.AMOUNT,
                  asset="crm"),
            _meta("iban", ("ES1", "ES2"), ctype=CType.IBAN, asset="core"),
        ]
        pairs = list(self.w.candidates(metas))
        # Every pair among the three declared identifiers, none with
        # `importe`, which the framework never mentions.
        self.assertEqual(sorted(pairs), [(0, 1), (0, 3), (1, 3)])
        self.assertTrue(all(2 not in p for p in pairs), pairs)

    def test_missing_framework_degrades_without_raising(self):
        w = FrameworkWorker(framework_path=Path("nope") / "absent.yml")
        left = _meta("dni", ("1", "2"), ctype=CType.NIF_ES)
        right = _meta("iban", ("a", "b"), ctype=CType.IBAN)
        self.assertEqual(list(w.evidence(left, right)), [])
        self.assertFalse(w.load_status()["loaded"])
        self.assertIsNotNone(w.load_status()["error"])

    def test_unparseable_framework_is_reported_not_swallowed(self):
        """A framework YAML that does not parse must be a finding.

        Silently degrading here is the same defect as a compliance
        score that cannot fail: the operator would believe their
        captured vocabulary was in play when nothing read it.
        """
        bad = Path(self._td.name) / "unparseable.yml"
        bad.write_text("entidades_criticas:\n  cliente:\n   - [oops\n",
                       encoding="utf-8")
        w = FrameworkWorker(framework_path=bad)
        status = w.load_status()
        self.assertFalse(status["loaded"], status)
        self.assertIsNotNone(status["error"])

    def test_wrong_shape_still_loads_but_yields_nothing(self):
        """The load succeeds (it is valid YAML) but the worker must not
        treat a list of entities as a mapping."""
        bad = Path(self._td.name) / "shape.yml"
        bad.write_text("entidades_criticas: [cliente, contrato]\n",
                       encoding="utf-8")
        w = FrameworkWorker(framework_path=bad)
        left = _meta("dni", ("1", "2"), ctype=CType.NIF_ES)
        right = _meta("iban", ("a", "b"), ctype=CType.IBAN)
        self.assertEqual(list(w.evidence(left, right)), [])

    def test_invalid_regex_in_the_framework_does_not_crash(self):
        """The operator's typo must not take the weave down."""
        path = Path(self._td.name) / "badregex.yml"
        path.write_text(
            "entidades_criticas:\n"
            "  cliente:\n"
            '    identificadores_esperados: [dni]\n'
            '    forma_legal: "([unclosed"\n',
            encoding="utf-8")
        w = FrameworkWorker(framework_path=path)
        left = _meta("dni", ("1", "2"), ctype=CType.NIF_ES)
        right = _meta("email", ("a@b.es", "c@d.es"), ctype=CType.EMAIL)
        self.assertEqual(list(w.evidence(left, right)), [])

    def test_column_name_normalisation(self):
        """Case and punctuation must not decide a crosswalk.

        The operator writes ``D.N.I.`` in a spreadsheet header; the
        framework says ``dni``. Both fold to the same token, so the
        declared-identifier branch fires.
        """
        left = _meta("D.N.I.", ("12345678A",), ctype=CType.NIF_ES,
                     asset="crm")
        right = _meta("iban", ("ES00000000000000000000",),
                      ctype=CType.IBAN, asset="core")
        evs = list(self.w.evidence(left, right))
        self.assertEqual(len(evs), 1, evs)
        self.assertEqual(evs[0].extras["left_identifiers"], ["dni"])

    def test_different_identifier_words_do_not_collide(self):
        """``nif`` and ``dni`` are different attributes in one schema.

        Folding case and punctuation must not merge two words the
        framework treats as distinct. If it did, a Spanish scheme's
        ``nif`` would crosswalk against a Latin-American ``dni``.
        """
        left = _meta("NIF", ("12345678A",), ctype=CType.NIF_ES,
                     asset="crm")
        right = _meta("iban", ("ES00000000000000000000",),
                      ctype=CType.IBAN, asset="core")
        self.assertEqual(list(self.w.evidence(left, right)), [])


if __name__ == "__main__":
    unittest.main()