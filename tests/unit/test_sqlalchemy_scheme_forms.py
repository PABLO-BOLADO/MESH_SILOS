"""The three SQLAlchemy URI spellings behave identically (U-06).

``sqlalchemy_connector.py``'s docstring advertises the driver-augmented form
(``sqlalchemy+mysql+pymysql://``) and the CLI accepts it — ``registry.open_silo``
routes any ``sqlalchemy+…`` to the generic factory. The HTTP API did not: the
allow-list and the data-root classifier looked up only the exact registry key,
so ``POST /api/silos`` answered **400** for a URI the CLI accepted.

Widening the allow-list alone would have been a *worse* bug: ``_scheme_kind``
answers ``"path"`` for an unknown scheme, so a driver-augmented DSN would have
been treated as a filename and checked against the data root. The fix resolves
the whole ``sqlalchemy+…`` family through one place, and these tests pin both
halves: it is accepted, *and* it is still classified as a DSN whose local files
are checked.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mesh_silos.backend.app import _scheme_allowed, _scheme_kind, _validate_uri
from mesh_silos.backend.errors import MeshSilosError


class TestSqlalchemySchemeForms(unittest.TestCase):
    def test_the_driver_augmented_forms_are_allowed(self):
        self.assertTrue(_scheme_allowed("sqlalchemy+mysql+pymysql"))
        self.assertTrue(_scheme_allowed("sqlalchemy+postgresql+psycopg"))
        # The plain forms keep working.
        self.assertTrue(_scheme_allowed("sqlalchemy"))
        self.assertTrue(_scheme_allowed("sqlalchemy+postgresql"))

    def test_it_is_classified_as_a_dsn_not_a_path(self):
        self.assertEqual(_scheme_kind("sqlalchemy+mysql+pymysql"), "dsn")
        self.assertEqual(_scheme_kind("sqlalchemy"), "dsn")

    def test_it_validates_over_the_http_path(self):
        with TemporaryDirectory() as td:
            scheme, rest = _validate_uri(
                "sqlalchemy+postgresql+psycopg://u:p@host:5432/db", root=Path(td)
            )
        self.assertEqual(scheme, "sqlalchemy+postgresql+psycopg")
        self.assertEqual(rest, "//u:p@host:5432/db")

    def test_a_local_file_named_by_a_driver_augmented_dsn_is_still_checked(self):
        """The security half: widening the allow-list must not open a file path."""
        outside = r"C:\no-such-root\secret.db" if os.name == "nt" else "/etc/passwd"
        with TemporaryDirectory() as td:
            with self.assertRaises(MeshSilosError):
                _validate_uri(f"sqlalchemy+sqlite+pysqlite:///{outside}", root=Path(td))

    def test_an_unknown_scheme_is_still_refused(self):
        with TemporaryDirectory() as td:
            with self.assertRaises(MeshSilosError):
                _validate_uri("not-a-real-db://host/db", root=Path(td))


if __name__ == "__main__":
    unittest.main()
