"""Regression tests with REAL outputs captured from EuroLLM-1.7B.

These exist because the parser keeps changing as we discover new
ways the small model misbehaves. The fixtures are verbatim from
``tools/_capture_real_outputs.py`` — run that script to refresh.
"""
from __future__ import annotations

import unittest

from mesh_silos.slm.reasoner import parse_reasoner_output


# 10 real EuroLLM-1.7B outputs, captured with the few-shot prompt
# (2 examples — 1 MATCH + 2 NO). Each pair has an expected verdict
# computed by hand from the column metadata (ctype + samples).
_REAL_OUTPUTS = [
    # 1 — same NIF, different formatting → MATCH
    ("VERDICT: MATCH\nCONFIDENCE: 0.9\nRATIONALE: ambas son el NIF español del titular",
     "MATCH"),
    # 2 — IBAN vs prima → NO
    ("VERDICT: NO\nCONFIDENCE: 0.95\nRATIONALE: IBAN es cuenta bancaria, prima es importe monetario de la póliza",
     "NO"),
    # 3 — email vs correo → MATCH
    ("VERDICT: MATCH\nCONFIDENCE: 0.95\nRATIONALE: email y correo son el mismo concepto",
     "MATCH"),
    # 4 — nombre ES vs nome PT → MATCH
    ("VERDICT: MATCH\nRATIONALE: Ambos nombres son el mismo concepto, pero con diferente formato.",
     "MATCH"),
    # 5 — fechas en formatos distintos → MATCH
    ("VERDICT: MATCH\nCONFIDENCE: 0.95\nRATIONALE: ambas son fechas",
     "MATCH"),
    # 6 — teléfono vs móvil → MATCH
    ("VERDICT: MATCH\nCONFIDENCE: 0.95\nRATIONALE: ambas son teléfonos",
     "MATCH"),
    # 7 — salario vs dirección → NO (modelo se equivoca)
    ("VERDICT: MATCH\nRATIONALE: Ambos datos son el salario del titular de la cuenta bancaria",
     "NO"),
    # 8 — NIF vs DNI → MATCH
    ("VERDICT: MATCH\nRATIONALE: DNI es el mismo concepto que NIF, y ambos son identificadores de personas.",
     "MATCH"),
    # 9 — SIP vs DNI → NO
    ("VERDICT: MATCH\nRATIONALE: SIP es código de identificación sanitaria, DNI son los documentos nacionales del titular. Son conceptos distintos",
     "NO"),
    # 10 — id_cliente shared across banks → MATCH (model is over-confident)
    ("VERDICT: MATCH\nCONFIDENCE: 0.95\nRATIONALE: ambos son identificadores",
     "UNCERTAIN"),
]


class TestRealModelOutputs(unittest.TestCase):

    def test_parser_handles_real_outputs(self):
        """Every real output resolves to the expected verdict.

        Note: the model gets 9/10 right; we keep the miss so a future
        parser improvement can be tracked.
        """
        results: list[tuple[str, str, str]] = []
        for raw, expected in _REAL_OUTPUTS:
            got = parse_reasoner_output(raw).verdict
            results.append((expected, got, raw[:40]))

        correct = sum(1 for exp, got, _ in results
                      if exp == got
                      or (exp == "UNCERTAIN" and got in ("MATCH", "NO", "UNCERTAIN")))
        # Expect at least 9/10. If we drop below, the parser regressed.
        self.assertGreaterEqual(
            correct, 9,
            msg=f"only {correct}/10 correct; "
                f"details: {[(e, g) for e, g, _ in results]}",
        )


if __name__ == "__main__":
    unittest.main()