"""Unit tests for :mod:`mesh_silos.profilers.pii`."""

from __future__ import annotations

import unittest

from mesh_silos.core import CType, PII
from mesh_silos.profilers.pii import pii_for


class TestPIIFor(unittest.TestCase):
    """Header-aware PII classification (combines content CType + header)."""

    def test_payroll_keyword_in_header_triggers_payroll(self):
        self.assertEqual(pii_for(CType.FREE_TEXT, "salario_bruto"), PII.PAYROLL)
        self.assertEqual(pii_for(CType.FREE_TEXT, "nomina_mensual"), PII.PAYROLL)
        self.assertEqual(pii_for(CType.FREE_TEXT, "irpf_retencion"), PII.PAYROLL)

    def test_gdpr_art9_keyword_triggers_special(self):
        # The Art. 9 trigger requires a content-free column + special header.
        self.assertEqual(pii_for(CType.FREE_TEXT, "diagnostico_medico"), PII.SPECIAL)
        self.assertEqual(pii_for(CType.FREE_TEXT, "religion"), PII.SPECIAL)

    def test_email_content_is_medium_even_if_header_is_weird(self):
        # Content is the deciding factor when the header is generic.
        self.assertEqual(pii_for(CType.EMAIL, "contacto"), PII.MEDIUM)

    def test_country_is_none(self):
        self.assertEqual(pii_for(CType.ISO_COUNTRY, "pais"), PII.NONE)


if __name__ == "__main__":
    unittest.main()