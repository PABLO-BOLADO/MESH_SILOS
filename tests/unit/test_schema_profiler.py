"""Unit tests for :mod:`mesh_silos.profilers.schema`."""

from __future__ import annotations

import unittest

from mesh_silos.core import CType
from mesh_silos.profilers.schema import profile_column, pii_level


class TestProfileColumn(unittest.TestCase):
    """Content-derived CType detection. Headers are NOT consulted here."""

    def test_email(self):
        self.assertEqual(
            profile_column([
                "ana.alonso@example-bank.example",
                "bruno.barros@synthetic-bank.example",
                "carla.carvalho@example-bank.example",
            ]),
            CType.EMAIL,
        )

    def test_phone_e164(self):
        self.assertEqual(
            profile_column(["+34666123456", "+34666789101", "+34611002123"]),
            CType.PHONE_E164,
        )

    def test_nif_es(self):
        self.assertEqual(
            profile_column(["12345678Z", "87654321X", "11223344B"]),
            CType.NIF_ES,
        )

    def test_nif_pt(self):
        self.assertEqual(
            profile_column(["123456789", "987654321", "111222333"]),
            CType.NIF_PT,
        )

    def test_cif_es(self):
        self.assertEqual(
            profile_column(["A12345678", "B87654321", "A1234567B"]),
            CType.CIF_ES,
        )

    def test_iban(self):
        self.assertEqual(
            profile_column([
                "ES7621000000000000000001",
                "ES7621000000000000000002",
                "ES7621000000000000000003",
            ]),
            CType.IBAN,
        )

    def test_bic(self):
        self.assertEqual(
            profile_column(["CAIXESBBXXX", "BBVAESMM", "BSCHESMMXXX"]),
            CType.BIC,
        )

    def test_datetime(self):
        self.assertEqual(
            profile_column([
                "2024-01-15T09:30:00",
                "2024-02-20T11:00:00Z",
                "2024-03-25T14:30:00.123+02:00",
            ]),
            CType.DATETIME,
        )

    def test_date(self):
        self.assertEqual(
            profile_column(["2024-01-15", "2024-02-20", "2024-03-25"]),
            CType.DATE,
        )

    def test_amount(self):
        self.assertEqual(
            profile_column(["1.50", "1.234,56", "9999.99"]),
            CType.AMOUNT,
        )

    def test_boolean(self):
        self.assertEqual(
            profile_column(["true", "false", "true"]),
            CType.BOOLEAN,
        )

    def test_enum_low_cardinality(self):
        self.assertEqual(
            profile_column(["retail", "premium", "wealth", "retail", "premium"]),
            CType.ENUM,
        )

    def test_iso_country(self):
        self.assertEqual(profile_column(["ES", "PT", "FR", "DE"]), CType.ISO_COUNTRY)

    def test_iso_currency(self):
        self.assertEqual(profile_column(["EUR", "USD", "GBP"]), CType.ISO_CURRENCY)

    def test_id_strong_long_digits_unique(self):
        self.assertEqual(
            profile_column([
                "1234567890123",
                "2345678901234",
                "3456789012345",
                "4567890123456",
            ]),
            CType.ID_STRONG,
        )

    def test_name(self):
        self.assertEqual(
            profile_column(["Ana Alonso", "Bruno Barros", "Carla Carvalho"]),
            CType.NAME,
        )

    def test_address(self):
        self.assertEqual(
            profile_column([
                "12 Calle Mayor, Madrid",
                "34 Av. Diagonal, Barcelona",
                "5 Praça do Comércio, Lisboa",
            ]),
            CType.ADDRESS,
        )

    def test_unknown_on_garbage(self):
        self.assertEqual(
            profile_column(["!!!", "@@@", "###"]),
            CType.UNKNOWN,
        )

    def test_unknown_on_too_few_samples(self):
        # Fewer than 3 non-null samples must NOT commit to a type.
        self.assertEqual(profile_column(["a@b.com"]), CType.UNKNOWN)
        self.assertEqual(profile_column([]), CType.UNKNOWN)


class TestPIILevel(unittest.TestCase):
    """The schema profiler must assign at least MEDIUM to direct identifiers."""

    def test_email_is_medium(self):
        self.assertEqual(pii_level(CType.EMAIL), PII.MEDIUM)

    def test_nif_is_high(self):
        self.assertEqual(pii_level(CType.NIF_ES), PII.HIGH)

    def test_iban_is_high(self):
        self.assertEqual(pii_level(CType.IBAN), PII.HIGH)

    def test_country_is_none(self):
        self.assertEqual(pii_level(CType.ISO_COUNTRY), PII.NONE)


# Import PII lazily so the test file still compiles if the enum renames.
from mesh_silos.core import PII  # noqa: E402


if __name__ == "__main__":
    unittest.main()