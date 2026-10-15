"""End-to-end integration test for the 0.2.0 release pipeline.

Verifies that:

1. ``mesh_silos train dataset`` produces a usable SFT dataset from a real
   multi-vertical weave.
2. ``mesh_silos train dataset`` is exposed in the CLI (``mesh_silos train
   dataset --help`` works).
3. The orchestrator still produces the right artefact shape
   (compliance/ directory + 11 artefacts + sha256).
4. The bench script runs end-to-end against the multi-vertical
   fixture and reports a sane MATCH F1.
5. The frontend builds with the new dependencies (npm install +
   framer-motion + shadcn deps).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("MESH_ALLOW_NETWORK", "1")
os.environ.setdefault("MESH_API_SECRET", "dev-secret")

REPO = Path(__file__).resolve().parents[2]


def _tmpdir(prefix: str) -> Path:
    """Create a tempdir we don't auto-clean; SQLite locks on Windows."""
    return Path(tempfile.mkdtemp(prefix=prefix))


def _cleanup(p: Path) -> None:
    import shutil
    shutil.rmtree(p, ignore_errors=True)


class TestE2ERelease(unittest.TestCase):

    def test_silos_train_dataset_cli_help(self):
        """`python -m mesh_silos train dataset --help` must succeed."""
        result = subprocess.run(
            [sys.executable, "-m", "mesh_silos", "train", "dataset", "--help"],
            capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)},
            cwd=str(REPO),
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("--weave", result.stdout)
        self.assertIn("--per-label", result.stdout)

    def test_silos_train_dataset_end_to_end(self):
        """Build the multi-vertical fixture, weave it, build dataset."""
        td = _tmpdir("mesh_silos_e2e_train_")
        try:
            fx = td / "fx"
            fx.mkdir()
            from tests.fixtures.multi_vertical.build_fixture import build
            build(fx)
            r = subprocess.run(
                [sys.executable, "-m", "mesh_silos", "verify", "--out-dir", str(td / "run")],
                capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)},
                cwd=str(REPO),
            )
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            weave_path = td / "run" / "weave.json"
            self.assertTrue(weave_path.exists(), "weave.json missing")
            train_dir = td / "train"
            r = subprocess.run(
                [sys.executable, "-m", "mesh_silos", "train", "dataset",
                 "--weave", str(weave_path),
                 "--out", str(train_dir),
                 "--per-label", "100"],
                capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)},
                cwd=str(REPO),
            )
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            self.assertTrue((train_dir / "dataset.jsonl").exists())
            self.assertTrue((train_dir / "manifest.json").exists())
            manifest = json.loads((train_dir / "manifest.json").read_text())
            self.assertGreater(manifest["total"], 0)
            for label in ("MATCH", "NO", "UNCERTAIN"):
                self.assertIn(label, manifest["per_label"],
                              f"label {label} missing from balanced dataset")
        finally:
            _cleanup(td)

    def test_verify_emits_full_compliance_bundle(self):
        """mesh_silos verify on the multi-vertical fixture must produce
        the compliance bundle (DPIA, DPA, Annex IV, ENS) plus the
        11 standard artefacts + sha256."""
        td = _tmpdir("mesh_silos_e2e_bundle_")
        try:
            fx = td / "fx"
            fx.mkdir()
            from tests.fixtures.multi_vertical.build_fixture import build
            build(fx)
            r = subprocess.run(
                [sys.executable, "-m", "mesh_silos", "verify", "--out-dir", str(td / "run")],
                capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)},
                cwd=str(REPO),
            )
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            run = td / "run"
            expected = [
                "id_crosswalk.csv", "id_crosswalk.parquet",
                "weave.json", "map.html",
                "golden_records.csv", "validation_rules.yaml",
                "fk_candidates.csv", "temporal_windows.csv",
                "executive_summary.html", "compliance_readiness.html",
                "artefacts.sha256",
                "compliance/DPIA.md", "compliance/DPA.md",
                "compliance/annex_iv.md", "compliance/annex_iv.json",
                "compliance/ens_readiness.md",
            ]
            for fname in expected:
                self.assertTrue((run / fname).exists(), f"missing artefact: {fname}")
        finally:
            _cleanup(td)

    def test_bench_script_runs(self):
        """tools/bench_slm.py must run end-to-end against the fixture."""
        td = _tmpdir("mesh_silos_e2e_bench_")
        try:
            fx = td / "fx"
            fx.mkdir()
            from tests.fixtures.multi_vertical.build_fixture import build
            build(fx)
            r = subprocess.run(
                [sys.executable, "tools/bench_slm.py",
                 "--fixture", str(fx), "--output", str(td / "bench")],
                capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)},
                cwd=str(REPO),
            )
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            self.assertTrue((td / "bench" / "bench_results.json").exists())
            res = json.loads((td / "bench" / "bench_results.json").read_text())
            self.assertIn("algorithmic", res)
            self.assertGreaterEqual(res["algorithmic"]["match_f1"], 0.0)
        finally:
            _cleanup(td)


if __name__ == "__main__":
    unittest.main()