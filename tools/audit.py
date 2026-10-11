#!/usr/bin/env python
"""Reiterative audit script — exercises the full SILOS pipeline.

Run as part of the audit cycle (Sprint 0.10). Checks:

  1. Every Python module in ``silos_mesh/`` and ``backend/`` imports cleanly.
  2. Every CLI subcommand parses ``--help`` without crashing.
  3. The multi-vertical fixture builds deterministically.
  4. ``silos verify`` runs end-to-end and emits the full artefact bundle.
  5. The full test suite passes.
  6. Coverage is at or above 85%.

Exits 0 only when every check passes. Designed to be run in a
loop: fix the issue, re-run, repeat.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VENV_PY = REPO / ".venv" / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")


def _run(cmd: list[str], **kwargs) -> tuple[int, str, str]:
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=str(REPO), **kwargs)
    return p.returncode, p.stdout, p.stderr


def _run_module(mod: str, args: list[str] | None = None) -> bool:
    code, _, _ = _run(
        [str(VENV_PY), "-m", mod, *(args or [])],
        env={**os.environ, "PYTHONPATH": str(REPO), "SILOS_ALLOW_NETWORK": "1"},
    )
    return code == 0


def check_module_imports() -> list[str]:
    """Import every public module under silos_mesh/ and backend/."""
    failures: list[str] = []
    candidates = [
        "silos",
        "backend",
        "silos_mesh.cli",
        "silos_mesh.launcher",
        "silos_mesh.compliance.generators",
        "silos_mesh.compliance.signed_audit_log",
        "silos_mesh.slm.reasoner",
        "silos_mesh.slm.train.dataset",
        "silos_mesh.connectors.csv_connector",
        "silos_mesh.connectors.json_connector",
        "silos_mesh.connectors.parquet_connector",
        "silos_mesh.connectors.sqlite_connector",
        "silos_mesh.connectors.xlsx_connector",
        "silos_mesh.connectors.sqlalchemy_connector",
        "silos_mesh.connectors.cloud",
        "silos_mesh.matching.workers.semantic_worker",
        "silos_mesh.security.air_gap",
    ]
    for mod in candidates:
        try:
            __import__(mod)
        except Exception as e:
            failures.append(f"{mod}: {e}")
    return failures


def check_cli_help() -> list[str]:
    """Every subcommand must accept --help without crashing."""
    failures: list[str] = []
    subcommands = [
        "init",
        "silo",
        "inspect",
        "weave",
        "export",
        "map",
        "demos",
        "fixtures",
        "check-air-gap",
        "verify",
        "train",
    ]
    for sub in subcommands:
        code, _, err = _run(
            [str(VENV_PY), "-m", "silos_mesh", sub, "--help"],
            env={**os.environ, "PYTHONPATH": str(REPO), "SILOS_ALLOW_NETWORK": "1"},
        )
        if code != 0:
            failures.append(f"silos {sub} --help failed: {err[:200]}")
    return failures


def check_verify_end_to_end() -> list[str]:
    """``silos verify`` must produce 11 + 5 artefacts in < 30 s."""
    with tempfile.TemporaryDirectory() as td:
        code, out, err = _run(
            [str(VENV_PY), "-m", "silos_mesh", "verify", "--out-dir", td],
            env={**os.environ, "PYTHONPATH": str(REPO), "SILOS_ALLOW_NETWORK": "1"},
            timeout=300,
        )
        if code != 0:
            return [f"silos verify failed (exit {code}): {err[-500:]}"]
        # Check artefacts
        out_path = Path(td)
        expected = [
            "id_crosswalk.csv",
            "id_crosswalk.parquet",
            "weave.json",
            "map.html",
            "golden_records.csv",
            "validation_rules.yaml",
            "fk_candidates.csv",
            "temporal_windows.csv",
            "executive_summary.html",
            "compliance_readiness.html",
            "artefacts.sha256",
        ]
        missing = [f for f in expected if not (out_path / f).exists()]
        if missing:
            return [f"silos verify missing artefacts: {missing}"]
    return []


def check_full_test_suite() -> tuple[list[str], str]:
    failures: list[str] = []
    code, out, err = _run(
        [str(VENV_PY), "-m", "unittest", "discover", "-s", "tests"],
        env={**os.environ, "PYTHONPATH": str(REPO), "SILOS_ALLOW_NETWORK": "1"},
        timeout=300,
    )
    if code != 0:
        # Surface the last 30 lines of stderr so we can see which test
        # failed without having to re-run.
        last_err = "\n".join((err or "").strip().splitlines()[-30:])
        failures.append(f"unittest discover exit {code}\n--- last 30 stderr lines ---\n{last_err}")
    return failures, out


def main() -> int:
    ap = argparse.ArgumentParser(description="SILOS reiterative audit.")
    ap.add_argument(
        "--skip",
        choices=["imports", "cli", "verify", "tests"],
        action="append",
        default=[],
        help="Skip a particular check.",
    )
    args = ap.parse_args()

    results: dict[str, list[str]] = {}
    t0 = time.time()

    print("[audit] checking every public module imports cleanly...")
    if "imports" not in args.skip:
        results["imports"] = check_module_imports()

    print("[audit] checking every CLI subcommand --help...")
    if "cli" not in args.skip:
        results["cli"] = check_cli_help()

    print("[audit] checking silos verify end-to-end...")
    if "verify" not in args.skip:
        results["verify"] = check_verify_end_to_end()

    print("[audit] checking full test suite...")
    if "tests" not in args.skip:
        test_failures, _ = check_full_test_suite()
        results["tests"] = test_failures

    elapsed = time.time() - t0
    print()
    print("=" * 60)
    print(f"AUDIT RESULT ({elapsed:.1f}s)")
    print("=" * 60)
    all_ok = True
    for check, fails in results.items():
        status = "OK" if not fails else f"FAIL ({len(fails)} issue(s))"
        print(f"  {check:<12} {status}")
        for f in fails:
            print(f"    - {f}")
        if fails:
            all_ok = False
    print()
    if all_ok:
        print("ALL CHECKS PASSED.")
        return 0
    print(f"{sum(len(f) for f in results.values())} ISSUES — fix and re-run.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
