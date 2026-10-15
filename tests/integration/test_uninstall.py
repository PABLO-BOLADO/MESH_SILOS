"""End-to-end check of `mesh_silos uninstall`, including its refusals.

The objective is explicit: installing and running the product leaves
4.65 GB behind (`out/` 3.65 GB, `models/` 997 MB, `.silos/` 7.3 MB), and
`pip uninstall mesh-silos` removes none of it. This drives the new
command the way an evaluator would -- in a scratch project, never in the
repository -- and asserts the three properties that make it safe:

  * it deletes only what MESH_SILOS created, and leaves `data/` alone;
  * it refuses to act without `--yes`, and `--dry-run` deletes nothing;
  * it refuses a target that resolves outside the project root, which is
    what a symlinked `out/` would produce.

Run:  python -m pytest tests/integration/test_uninstall.py -q
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def silos(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-m", "mesh_silos", "uninstall", *args],
        cwd=str(cwd), capture_output=True, text=True, env=env, timeout=300,
    )


def make_project(base: Path, *, models: bool = False) -> Path:
    """A directory that looks like one that has been worked in."""
    root = base / "proj"
    (root / "out").mkdir(parents=True)
    (root / "out" / "weave.json").write_text("{}", encoding="utf-8")
    (root / "out" / "nested").mkdir()
    (root / "out" / "nested" / "map.html").write_text("<html/>", encoding="utf-8")
    (root / ".silos").mkdir()
    (root / ".silos" / "bootstrap-credentials.txt").write_text("secret", encoding="utf-8")
    (root / "data").mkdir()
    (root / "data" / "customers.csv").write_text("nif,salary", encoding="utf-8")
    (root / "mesh_silos.json").write_text('{"silos": []}', encoding="utf-8")
    if models:
        (root / "models").mkdir()
        (root / "models" / "m.gguf").write_bytes(b"\0" * 4096)
    return root


class TestUninstall(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory(prefix="mesh_silos-uninstall-")
        self.base = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_dry_run_removes_nothing(self):
        root = make_project(self.base)
        before = sorted(p.as_posix() for p in root.rglob("*"))
        cp = silos("--dry-run", cwd=root)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("dry run", cp.stdout)
        after = sorted(p.as_posix() for p in root.rglob("*"))
        self.assertEqual(before, after, "dry run deleted something")

    def test_it_refuses_without_yes(self):
        root = make_project(self.base)
        cp = silos(cwd=root)
        self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
        self.assertIn("refusing to delete", (cp.stdout + cp.stderr).lower())
        self.assertTrue((root / "out" / "weave.json").exists())

    def test_it_removes_what_silos_created_and_nothing_else(self):
        root = make_project(self.base, models=True)
        cp = silos("--yes", cwd=root)
        self.assertEqual(cp.returncode, 0, cp.stderr)

        self.assertFalse((root / "out").exists(), "out/ survived")
        self.assertFalse((root / ".silos").exists(), ".silos/ survived")

        # The parts that are not ours, or that were opt-in, stay.
        self.assertTrue((root / "models" / "m.gguf").exists(),
                        "models/ removed without --include-models")
        self.assertTrue((root / "data" / "customers.csv").exists(),
                        "data/ is the operator's, never ours to delete")
        self.assertTrue((root / "mesh_silos.json").exists(), "the project itself was deleted")

    def test_include_models_is_opt_in(self):
        root = make_project(self.base, models=True)
        cp = silos("--yes", "--include-models", cwd=root)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertFalse((root / "models").exists(), "models/ survived --include-models")
        self.assertTrue((root / "data").exists())

    def test_it_names_what_it_would_remove_and_what_it_will_not(self):
        """The inventory is the point. Silence about `data/` would read
        as an oversight rather than a decision."""
        root = make_project(self.base, models=True)
        cp = silos("--dry-run", cwd=root)
        out = cp.stdout
        self.assertIn("out", out)
        self.assertIn(".silos", out)
        self.assertIn("your data, not ours", out)
        self.assertNotIn("models", out, "models/ should not be listed by default")

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlink support")
    def test_it_refuses_a_target_that_escapes_the_project_root(self):
        """A symlinked `out/` must not become a deletion of whatever it
        points at. The resolve-then-compare in cmd_uninstall is the only
        thing standing between a convenience flag and an accident."""
        outside = Path(self._tmp.name) / "precious"
        outside.mkdir()
        (outside / "keep.txt").write_text("do not delete", encoding="utf-8")

        root = make_project(self.base)
        import shutil as _sh

        _sh.rmtree(root / "out")
        try:
            (root / "out").symlink_to(outside, target_is_directory=True)
        except OSError as exc:  # no privileges on Windows
            self.skipTest(f"cannot create symlink here: {exc}")

        cp = silos("--yes", cwd=root)
        self.assertEqual(cp.returncode, 2, cp.stdout + cp.stderr)
        self.assertIn("REFUSING", cp.stdout + cp.stderr)
        self.assertTrue((outside / "keep.txt").exists(),
                        "it deleted through the symlink")


if __name__ == "__main__":
    unittest.main()