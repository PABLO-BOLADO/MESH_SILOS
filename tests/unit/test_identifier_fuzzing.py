"""Fuzz the identifier handling: no hostile name reaches SQL as code.

The identifier path is the one place MESH_SILOS interpolates third-party text
into SQL (it cannot bind an identifier as a parameter). Three connectors
carry a copy of the guard, and v0.8.41/0.8.42 changed two of them from
*reject* to *quote*. A single hand-written example would not tell you the
quoting holds for the shapes an attacker actually tries, so this fuzzes a
deterministic corpus of hostile names through the real SQLite connector
and asserts two properties every time:

* the operation never turns the name into executable SQL — the decoy table
  the payload names is still there, with its row; and
* a legitimate name the payload is *shaped* like (a space, an accent, a
  quote) is still readable — quoting, not rejection.

Deterministic (fixed seed, fixed corpus): a fuzz test that fails once in
twenty runs is a fuzz test people disable.
"""

from __future__ import annotations

import random
import sqlite3
import tempfile
import unittest
from pathlib import Path

from mesh_silos.connectors.sqlite_connector import SQLiteConnector
from mesh_silos.fabric.identifiers import UnsafeIdentifierError, quote_identifier

#: Pieces an injection tries to use. Combined randomly into table names.
_PIECES = [
    '"', "'", ";", "--", "/*", "*/", "`", "[", "]", ")", "(", "\n", "\t",
    "DROP", "TABLE", "SELECT", "1=1", "UNION", "xp_", "/**/", "\\", "\\x00",
]

#: Deliberately-legal names that must survive quoting (not be rejected).
_LEGIT = [
    "Order Details", "nómina", "cliente/ventas", "2024-revenue", "a.b",
    "O'Brien", 'q"d', "tabla con espacios", "Ünïcode_ñ", "col[1]",
]


def _clone_seed(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE seed (id INTEGER, v TEXT)")
        conn.execute("INSERT INTO seed VALUES (1, 'x')")
        conn.execute("CREATE TABLE decoy (id INTEGER)")
        conn.execute("INSERT INTO decoy VALUES (7)")
        conn.commit()
    finally:
        conn.close()


class TestIdentifierFuzzing(unittest.TestCase):

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="mesh_silos-fuzz-")
        self.db = Path(self._td.name) / "s.sqlite"
        _clone_seed(self.db)

    def tearDown(self) -> None:
        self._td.cleanup()

    def _decoy_rows(self) -> int:
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute("SELECT COUNT(*) FROM decoy").fetchone()[0]
        finally:
            conn.close()

    def test_quote_identifier_always_yields_one_inert_token(self):
        rng = random.Random(1337)
        for _ in range(500):
            n = rng.randint(1, 6)
            name = "".join(rng.choice(_PIECES) for _ in range(n)) or "x"
            try:
                quoted = quote_identifier(name)
            except UnsafeIdentifierError:
                # The guard's own refusals (empty/whitespace-only, NUL,
                # over-length) are the other legitimate outcome.
                continue
            self.assertTrue(quoted.startswith('"') and quoted.endswith('"'))
            # The only unescaped quotes are the two delimiters: an interior
            # quote must be doubled.
            interior = quoted[1:-1]
            self.assertNotIn('"', interior.replace('""', ""))

    def test_hostile_names_never_execute_and_legit_names_read(self):
        conn = SQLiteConnector(str(self.db), "fuzz")
        try:
            rng = random.Random(1337)
            for _ in range(200):
                n = rng.randint(1, 6)
                name = "".join(rng.choice(_PIECES) for _ in range(n)) or "x"
                for bad in (name, f"{name}; DROP TABLE decoy", f'"{name}"'):
                    try:
                        list(conn.values(bad, "id"))
                    except Exception:
                        pass  # a name that is not a table is allowed to fail
                # Whatever happened, the decoy the payloads name is intact.
                self.assertEqual(
                    self._decoy_rows(), 1,
                    f"a hostile name executed SQL: {name!r}",
                )

            # Legitimate awkward names are readable, not rejected.
            for good in _LEGIT:
                seed = sqlite3.connect(self.db)
                try:
                    seed.execute(f"CREATE TABLE {quote_identifier(good)} (id INTEGER, v TEXT)")
                    seed.execute(f"INSERT INTO {quote_identifier(good)} VALUES (1, 'ok')")
                    seed.commit()
                finally:
                    seed.close()
                assets = {a.name for a in conn.assets()}
                self.assertIn(good, assets, f"{good!r} was skipped, not read")
                self.assertEqual(list(conn.values(good, "v")), ["ok"])
        finally:
            conn.close()
        self.assertEqual(self._decoy_rows(), 1)


if __name__ == "__main__":
    unittest.main()
