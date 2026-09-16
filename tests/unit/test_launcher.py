"""Unit tests for the one-click launcher."""

from __future__ import annotations

import os
import socket
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("SILOS_ALLOW_NETWORK", "1")
os.environ.setdefault("SILOS_API_SECRET", "dev-secret")

from silos.launcher import _find_free_port, _resolve_static_dir, _PORT


class TestLauncherInternals(unittest.TestCase):

    def test_find_free_port_returns_a_listening_port(self):
        port = _find_free_port()
        self.assertGreater(port, 1024)
        self.assertLess(port, 65536)
        # We can't actually open the connection because the air-gap
        # guard patches ``socket.create_connection``. Bind a fresh
        # socket to the same port to assert it really was free.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                self.fail(f"port {port} reported free but bind failed")

    def test_resolve_static_dir_returns_none_for_missing(self):
        with tempfile.TemporaryDirectory() as td:
            nonexistent = Path(td) / "no_such_dir"
            os.environ["SILOS_FRONTEND_OUT"] = str(nonexistent)
            self.assertIsNone(_resolve_static_dir())

    def test_resolve_static_dir_returns_path_when_index_present(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "index.html").write_text("<html><body>silos</body></html>", encoding="utf-8")
            os.environ["SILOS_FRONTEND_OUT"] = str(td_path)
            self.assertEqual(_resolve_static_dir(), td_path)

    def test_port_global_starts_at_zero(self):
        # Module-level sentinel so we can reset between tests.
        self.assertEqual(_PORT, 0)


if __name__ == "__main__":
    unittest.main()