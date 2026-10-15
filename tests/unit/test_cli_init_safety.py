"""``mesh_silos init`` must never destroy a project that already exists.

Two regressions of the same shape lived here. The README one was fixed in
v0.7.3: ``tests/integration/test_cli.py`` runs ``mesh_silos init`` with the
repository as the working directory, so an unguarded write silently ate a
10 KB README on every full test run. The ``mesh_silos.json`` one sat one line
above it, unguarded until v0.8.9: ``mesh_silos init`` in a configured project
replaced the silo registry with ``{"silos": []}``.

The tests below pin both, and pin them the way the bug manifests — against a
real directory with real content — rather than by asserting on a return
value.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("MESH_ALLOW_NETWORK", "1")
os.environ.setdefault("MESH_API_SECRET", "dev-secret")

from mesh_silos.cli import cmd_init  # noqa: E402


class _Args:
    """``cmd_init`` takes a namespace it never reads; keep it honest."""

    def __getattr__(self, name: str):  # pragma: no cover - defensive
        raise AttributeError(name)


class TestInitDoesNotDestroyExistingProject(unittest.TestCase):

    def setUp(self) -> None:
        self._cwd = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory(prefix="mesh_silos_init_")
        self.root = Path(self.tmp.name)
        os.chdir(self.root)

    def tearDown(self) -> None:
        os.chdir(self._cwd)
        self.tmp.cleanup()

    def test_existing_config_is_kept(self):
        config = self.root / "mesh_silos.json"
        original = {"silos": [{"name": "crm", "uri": "csv:./crm.csv"}]}
        config.write_text(json.dumps(original, indent=2), encoding="utf-8")

        self.assertEqual(cmd_init(_Args()), 0)

        self.assertTrue(config.exists(), "mesh_silos init deleted mesh_silos.json")
        self.assertEqual(
            json.loads(config.read_text(encoding="utf-8")),
            original,
            "mesh_silos init wiped the silo registry",
        )

    def test_existing_readme_is_kept(self):
        readme = self.root / "README.md"
        readme.write_text("# a real project\n\nwith content worth keeping\n", encoding="utf-8")

        self.assertEqual(cmd_init(_Args()), 0)

        self.assertIn("worth keeping", readme.read_text(encoding="utf-8"))

    def test_fresh_directory_still_gets_both_files(self):
        """The guard must not turn ``init`` into a no-op."""
        self.assertEqual(cmd_init(_Args()), 0)

        config = self.root / "mesh_silos.json"
        readme = self.root / "README.md"
        self.assertTrue(config.exists(), "init did not create mesh_silos.json in a fresh project")
        self.assertEqual(json.loads(config.read_text(encoding="utf-8")), {"silos": []})
        self.assertTrue(readme.exists(), "init did not create README.md in a fresh project")

    def test_init_is_idempotent_on_a_real_project(self):
        """Running init twice must not change anything the second time."""
        self.assertEqual(cmd_init(_Args()), 0)
        config = self.root / "mesh_silos.json"
        config.write_text(json.dumps({"silos": [{"name": "erp", "uri": "csv:./erp.csv"}]}), encoding="utf-8")
        readme_bytes = (self.root / "README.md").read_bytes()

        self.assertEqual(cmd_init(_Args()), 0)

        self.assertEqual(
            json.loads(config.read_text(encoding="utf-8")),
            {"silos": [{"name": "erp", "uri": "csv:./erp.csv"}]},
        )
        self.assertEqual((self.root / "README.md").read_bytes(), readme_bytes)


if __name__ == "__main__":
    unittest.main()