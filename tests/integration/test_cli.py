"""Integration tests for the CLI."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class TestCLI(unittest.TestCase):

    def _run(self, *args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["Silos_ALLOW_NETWORK"] = "1"
        env["PYTHONPATH"] = str(ROOT)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, "-m", "silos_mesh", *args],
            capture_output=True,
            text=True,
            cwd=str(ROOT),
            env=env,
            timeout=180,
        )

    def test_help(self):
        cp = self._run("--help")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("silos", cp.stdout.lower())

    def test_version(self):
        cp = self._run("--version")
        self.assertEqual(cp.returncode, 0)
        # v0.6.3: this asserted a hardcoded "0.1", so it failed on every
        # release from 0.1.1 onward and taught everyone to ignore it.
        # Assert the version the package actually reports instead.
        from silos_mesh import __version__
        self.assertIn(__version__, cp.stdout)

    def test_check_air_gap(self):
        cp = self._run("check-air-gap")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("air-gap", cp.stdout.lower())

    def test_init_creates_project(self):
        with tempfile.TemporaryDirectory() as d:
            cp = self._run("init", env_extra={"TMPDIR": d})
            self.assertEqual(cp.returncode, 0, cp.stderr)

    def test_fixtures_then_verify(self):
        with tempfile.TemporaryDirectory() as d:
            cp = self._run("verify", "--out-dir", d)
            self.assertEqual(cp.returncode, 0, f"verify failed:\nSTDOUT:\n{cp.stdout}\nSTDERR:\n{cp.stderr}")
            out_dir = Path(d)
            for f in ("id_crosswalk.csv", "id_crosswalk.parquet", "weave.json", "map.html"):
                self.assertTrue((out_dir / f).exists(), f"missing {f}")


if __name__ == "__main__":
    unittest.main()