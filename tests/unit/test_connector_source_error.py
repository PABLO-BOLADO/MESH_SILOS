"""A broken source must say so in the project's own vocabulary.

A file that is not a SQLite database surfaced ``sqlite3.DatabaseError``
straight through the connector: a driver type naming neither the silo
nor the fact that this is a *source* problem. A caller asking "which of
my six sources is unreadable?" had to catch a driver exception and read
its message.

``ConnectorSourceError`` names the boundary. The driver exception is kept
as ``__cause__`` so nothing is lost — only the edge is named.
"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from mesh_silos.connectors import ConnectorSourceError, ReadOnlyError, open_silo
from mesh_silos.connectors.sqlite_connector import SQLiteConnector


class TestCorruptSourceRaisesATypedError(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mesh_silos_corrupt_")
        self.root = Path(self._tmp.name)
        self._open: list[SQLiteConnector] = []

    def tearDown(self):
        # A connector holds the SQLite file open; on Windows an unclosed
        # one makes tearDown fail on a file the test never intended to
        # keep. This has now bitten three separate test modules.
        for connector in self._open:
            try:
                connector.close()
            except Exception:
                pass
        self._tmp.cleanup()

    def _connector(self, name: str = "bank") -> SQLiteConnector:
        connector = SQLiteConnector(f"sqlite:{self._corrupt()}", name)
        self._open.append(connector)
        return connector

    def _corrupt(self) -> Path:
        path = self.root / "broken.sqlite"
        if not path.exists():
            path.write_text("this is definitely not a database", encoding="utf-8")
        return path

    def test_assets_raises_connector_source_error(self):
        with self.assertRaises(ConnectorSourceError) as ctx:
            self._connector().assets()
        message = str(ctx.exception)
        self.assertIn("bank", message, msg="the error must name the silo")
        self.assertIn("broken.sqlite", message, msg="the error must name the file")

    def test_the_driver_exception_is_preserved_as_the_cause(self):
        with self.assertRaises(ConnectorSourceError) as ctx:
            self._connector().assets()
        self.assertIsInstance(
            ctx.exception.__cause__,
            sqlite3.DatabaseError,
            msg="wrapping must not discard what actually went wrong",
        )

    def test_a_healthy_silo_still_works(self):
        path = self.root / "good.sqlite"
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE t (a TEXT)")
        con.execute("INSERT INTO t VALUES ('1')")
        con.commit()
        con.close()

        silo = open_silo(f"sqlite:{path}", name="bank")
        try:
            self.assertEqual([a.name for a in silo.assets()], ["t"])
        finally:
            silo.close()

    def test_it_is_not_a_read_only_error(self):
        """A corrupt file is not a refused write; conflating them misleads."""
        with self.assertRaises(ConnectorSourceError):
            self._connector().assets()
        self.assertFalse(
            issubclass(ConnectorSourceError, ReadOnlyError),
            msg="ConnectorSourceError must not inherit the read-only contract",
        )


if __name__ == "__main__":
    unittest.main()