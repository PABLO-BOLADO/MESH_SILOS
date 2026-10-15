"""Numbers the CLI prints must be the numbers it produced.

Two of them were not, and both were found by a smoke pass reading the
one line a CI log shows:

* ``verify`` printed "4 artefact(s)" with a literal 4 while hashing
  ``len(required)``, which is 10.
* ``fixtures`` returned a hand-written manifest listing five files while
  six were on disk — ``customers_pt.sqlite`` was built and never
  reported, so a consumer reading the manifest silently skipped a silo.

Both are now derived. These tests exist so the derivation cannot be
replaced by a literal again.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def run_cli(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "mesh_silos", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        env={
            **_clean_env(),
            "PYTHONPATH": str(REPO),
        },
        timeout=900,
    )


def _clean_env() -> dict[str, str]:
    import os

    env = dict(os.environ)
    env["MESH_ALLOW_NETWORK"] = "1"
    env["MESH_API_SECRET"] = "dev-secret"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class TestFixtureManifestMatchesDisk(unittest.TestCase):

    def test_every_file_written_is_listed(self):
        with tempfile.TemporaryDirectory(prefix="mesh_silos_manifest_") as td:
            root = Path(td)
            fx = root / "fx"
            proc = run_cli(["fixtures", "--out-dir", str(fx)], root)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

            listed = sorted(
                name
                for names in json.loads(proc.stdout)["assets"].values()
                for name in names
            )
            on_disk = sorted(p.name for p in fx.iterdir() if p.is_file())

            self.assertEqual(listed, on_disk, "the manifest and the directory disagree")
            self.assertEqual(
                len(listed),
                6,
                msg=f"expected six silos; got {listed} -- one may have stopped being written",
            )
            self.assertIn(
                "customers_pt.sqlite",
                listed,
                msg="the Portuguese silo was built but never reported",
            )


class TestVerifyReportsTheNumberItHashed(unittest.TestCase):
    """``artefacts.sha256`` and the line above it must agree."""

    def test_count_in_the_message_matches_the_manifest(self):
        with tempfile.TemporaryDirectory(prefix="mesh_silos_verify_") as td:
            root = Path(td)
            proc = run_cli(["verify", "--out-dir", str(root / "out")], root)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)

            sha = (root / "out" / "artefacts.sha256").read_text(encoding="utf-8")
            entries = [line for line in sha.splitlines() if line.strip()]
            self.assertGreater(len(entries), 1, msg="the manifest looks empty")

            line = next(
                ln for ln in proc.stdout.splitlines() if "artefact(s)" in ln
            )
            self.assertRegex(line, r"(\d+) artefact\(s\)")
            claimed = int(line.split("artefact")[0].strip().split()[-1])
            self.assertEqual(
                claimed,
                len(entries),
                msg=f"verify says {claimed} artefact(s) but hashed {len(entries)}",
            )

            # And every hash in the manifest must match the file it names.
            for entry in entries:
                digest, _, name = entry.partition("  ")
                path = root / "out" / name.strip()
                self.assertTrue(path.is_file(), msg=f"{name} listed but missing")
                actual = hashlib.sha256(path.read_bytes()).hexdigest()
                self.assertEqual(actual, digest, msg=f"{name} does not match its hash")


if __name__ == "__main__":
    unittest.main()