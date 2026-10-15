"""Verify every command the README tells a user to run actually works.

A README that lies is worse than no README, so each snippet is
executed against a throwaway project directory.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def run(args: list[str], cwd: Path) -> tuple[int, str, str]:
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    r = subprocess.run(
        [sys.executable, "-m", "mesh_silos", *args],
        cwd=str(cwd), env=env, capture_output=True, text=True, timeout=300)
    return r.returncode, r.stdout, r.stderr


def main() -> int:
    failures: list[str] = []

    def check(label: str, cond: bool, detail: str = "") -> None:
        print(f"  [{'OK ' if cond else 'FAIL'}] {label}")
        if not cond:
            if detail:
                print(f"         {detail.strip()[:300]}")
            failures.append(label)

    print("=== README command verification ===\n")

    rc, out, err = run(["--version"], REPO)
    # Compare against the version the package declares, not a literal:
    # this check used to break on every release.
    import re as _re
    toml = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    _pkg_version = _re.search(r'^version\s*=\s*"([^"]+)"', toml, _re.M).group(1)
    check("mesh_silos --version",
          rc == 0 and _re.search(rf"\b{_re.escape(_pkg_version)}\b", out),
          out + err)

    # A clean project directory.
    proj = Path(tempfile.mkdtemp(prefix="mesh_silos-readme-"))
    rc, out, err = run(["init"], proj)
    check("mesh_silos init", rc == 0, out + err)

    # Build a fixture we can register.
    rc, out, err = run(["fixtures"], proj)
    check("mesh_silos fixtures", rc == 0, out + err)

    fx = proj / "out" / "fixtures"
    csv_path = None
    if fx.exists():
        for p in sorted(fx.rglob("*")):
            if p.is_file() and p.suffix.lower() == ".csv":
                csv_path = p
                break
    check("fixture csv exists", csv_path is not None, str(fx))

    if csv_path is not None:
        rc, out, err = run(
            ["silo", "add", f"csv:{csv_path}", "--name", "crm"], proj)
        check("mesh_silos silo add csv:", rc == 0, out + err)

        sq = next((p for p in sorted(fx.rglob("*"))
                   if p.is_file() and p.suffix.lower() == ".sqlite"), None)
        if sq is not None:
            rc, out, err = run(
                ["silo", "add", f"sqlite:{sq}", "--name", "bank"], proj)
            check("mesh_silos silo add sqlite:", rc == 0, out + err)

    rc, out, err = run(["weave"], proj)
    check("mesh_silos weave", rc == 0, out + err)

    rc, out, err = run(["export"], proj)
    check("mesh_silos export", rc == 0, out + err)

    rc, out, err = run(["map"], proj)
    check("mesh_silos map", rc == 0, out + err)

    rc, out, err = run(["verify"], REPO)
    check("mesh_silos verify", rc == 0, out + err)

    rc, out, err = run(["check-air-gap"], REPO)
    check("mesh_silos check-air-gap", rc == 0, out + err)

    rc, out, err = run(["demos"], REPO)
    check("mesh_silos demos", rc == 0 and "synthetic_bank" in out, out + err)

    rc, out, err = run(["model", "info"], REPO)
    check("mesh_silos model info (may report unavailable)", rc in (0, 1), out + err)

    # Artefacts the README claims exist.
    produced = {p.name for p in (proj / "out").rglob("*") if p.is_file()}
    print(f"\n  artefacts produced in {proj/'out'}:")
    for name in sorted(produced):
        print(f"    {name}")
    for claim in ("id_crosswalk.csv", "golden_records.csv",
                  "fk_candidates.csv", "temporal_windows.csv",
                  "validation_rules.yaml", "map.html"):
        check(f"artefact {claim}", claim in produced)

    print()
    print("=" * 62)
    if failures:
        print(f"FAILURES ({len(failures)}): " + ", ".join(failures))
        return 1
    print("EVERY README COMMAND WORKS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())