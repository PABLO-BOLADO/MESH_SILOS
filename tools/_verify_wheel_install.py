"""Build a wheel and prove `silos verify` works from a clean install.

The acceptance question is not "does it run in the checkout" — it is
"does it work once installed". The fixture builders used to live only
under ``tests/``, so the product's own acceptance command failed with
``ModuleNotFoundError: No module named 'tests'`` on a wheel.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def run(cmd, cwd=None, env=None, timeout=900):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True,
                       text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


def main() -> int:
    failures = []

    def check(label, cond, detail=""):
        print(f"  [{'OK ' if cond else 'FAIL'}] {label}")
        if not cond:
            if detail:
                print(f"         {detail.strip()[:400]}")
            failures.append(label)

    td = Path(tempfile.mkdtemp(prefix="silos-wheel-"))
    vdir = td / "venv"

    print("=== clean wheel install ===\n")
    print("  building wheel...")
    rc, out, err = run([sys.executable, "-m", "build", "--wheel",
                        "--outdir", str(td / "dist")], cwd=str(REPO),
                       env={**os.environ, "PYTHONPATH": str(REPO)})
    if rc != 0:
        rc, out, err = run([sys.executable, "-m", "pip", "wheel",
                            "--no-deps", "-w", str(td / "dist"), "."],
                           cwd=str(REPO))
    wheels = list((td / "dist").glob("*.whl"))
    check("wheel built", rc == 0 and bool(wheels), out[-500:] + err[-500:])
    if not wheels:
        return 1
    whl = wheels[0]
    print(f"  wheel: {whl.name} ({whl.stat().st_size // 1024} KB)")

    print("  creating venv...")
    venv.EnvBuilder(with_pip=True, clear=True).create(str(vdir))
    py = vdir / "Scripts" / "python.exe"
    if not py.exists():
        py = vdir / "bin" / "python"

    rc, out, err = run([str(py), "-m", "pip", "install", "-q", str(whl)],
                       timeout=900)
    check("wheel installed", rc == 0, err[-600:])

    # Run from a NEUTRAL cwd so the repo cannot shadow the install.
    neutral = td / "neutral"
    neutral.mkdir()
    clean_env = {k: v for k, v in os.environ.items()
                 if k not in ("PYTHONPATH",)}

    print("\n  running from a neutral cwd (repo not on sys.path):")

    rc, out, err = run([str(py), "-m", "silos_mesh", "--version"], cwd=str(neutral),
                       env=clean_env)
    # The property is "the installed CLI reports the version the source
    # declares". This asserted the literal "0.7", a hardcoded prefix from
    # the v0.7 series: it could not pass again once the project moved to
    # 0.8, and a release gate that can only be red is a gate people stop
    # running. docs/ARCHITECTURE.md §8.12 recorded it as "will fail on
    # 0.8.0"; this is 0.8.38 and it did.
    #
    # The expected string is read from silos_mesh/__init__.py by regex rather
    # than imported: importing would put the checkout on sys.path, and
    # the point of this script is that nothing here comes from the repo
    # except the wheel.
    declared = re.search(r'__version__\s*=\s*"([^"]+)"',
                         (REPO / "silos_mesh" / "__init__.py").read_text(encoding="utf-8"))
    check("python -m silos_mesh --version",
          rc == 0 and declared is not None and declared.group(1) in out,
          out + err)

    rc, out, err = run([str(py), "-c",
                        "import silos_mesh, silos_mesh.cli; print(silos.__file__)"],
                       cwd=str(neutral), env=clean_env)
    installed_from = out.strip()
    check("imports from site-packages, not the repo",
          rc == 0 and "site-packages" in installed_from, installed_from + err)

    # THE acceptance command.
    rc, out, err = run([str(py), "-m", "silos_mesh", "verify", "--out-dir",
                        str(td / "run")], cwd=str(neutral),
                       env=clean_env, timeout=900)
    check("silos verify from a wheel", rc == 0,
          (out + err)[-700:])

    for art in ("weave.json", "id_crosswalk.csv", "map.html",
                "audit.jsonl", "compliance_readiness.html"):
        check(f"artefact {art}", (td / "run" / art).exists())

    rc, out, err = run([str(py), "-m", "silos_mesh", "fixtures"], cwd=str(neutral),
                       env=clean_env, timeout=300)
    check("silos fixtures from a wheel", rc == 0, (out + err)[-400:])

    print()
    print("=" * 64)
    if failures:
        print(f"FAILURES ({len(failures)}): " + ", ".join(failures))
        return 1
    print("THE INSTALLED PACKAGE WORKS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())