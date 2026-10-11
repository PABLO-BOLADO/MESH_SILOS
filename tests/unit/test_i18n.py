"""Unit tests for i18n catalogue."""

from __future__ import annotations

import unittest

from silos_mesh.i18n import t


class TestI18N(unittest.TestCase):

    def test_english(self):
        self.assertEqual(t("app.tagline", lang="en"), "Local-first virtual silo mapping.")

    def test_spanish(self):
        self.assertEqual(t("app.tagline", lang="es"), "Mapeo virtual de silos local-first.")

    def test_missing_key_returns_key(self):
        self.assertEqual(t("nonexistent.key", lang="en"), "nonexistent.key")

    def test_unknown_lang_returns_key(self):
        self.assertEqual(t("app.tagline", lang="xx"), "app.tagline")


if __name__ == "__main__":
    unittest.main()