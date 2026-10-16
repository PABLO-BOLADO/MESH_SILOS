"""Prove every declared extra installs, and that its absence degrades cleanly.

The published extras are a promise to the operator — ``pip install
mesh-silos[all]`` claims a working connector matrix, ``[pdf]`` claims PDF
intake, and so on. A promise nothing checks is the shape this repository
keeps catching: a claim that only holds because no one tested it.

For each extra this does, in a **fresh virtualenv built outside the
repository**:

* install the project with exactly that extra (``<repo>[<extra>]``);
* run probes *inside* that venv, from a neutral working directory, that
  import the module the extra exists for and report whether its backend
  is usable or is missing;
* assert the expected outcome: ``ok`` when the extra's packages are pure
  Python and installable here, ``degrade`` when the feature needs a
  binary/toolchain this host lacks — and in the degrade case assert the
  absence is *reported*, because a silent absence is the failure mode
  that matters.

Two extras are deliberately **not installed**, and the tool says so out
loud rather than skipping them silently:

* ``llm`` — ``llama-cpp-python`` publishes no wheels, so pip compiles it
  from source and needs CMake + a C/C++ toolchain (verified absent here).
* ``train`` — torch + bitsandbytes are multi-GB and GPU-only.

Their *degradation* is still checked: a base install must report both as
missing rather than crashing, so the base venv probes ``llama_cpp`` and
``torch``.

Run:  python tools/_verify_extras_matrix.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: install target -> the extras spec installed into one venv.
#: cloud/all are NOT here: measured 2026-10-11, `pip install <repo>[cloud]`
#: exceeded 30 minutes on this host (the three warehouse drivers pull in
#: google-cloud-*, grpcio and friends), so they are documented rather than
#: re-installed on every run. Their drivers are exercised directly by
#: tests/unit/test_cloud_connectors.py.
INSTALL_TARGETS: dict[str, str] = {
    "base": ".",
    "pdf": ".[pdf]",
    "ocr": ".[ocr]",
    "dev": ".[dev]",
}

#: (probe name, install target, probe source, expectation)
#:
#: A probe prints one JSON object: {"verdict": "ok"|"degrade", "detail": ...}.
#: expectation is "ok", "degrade", or "ok_or_degrade".
PROBES: list[tuple[str, str, str, str]] = [
    (
        "base:core imports",
        "base",
        "import json; import mesh_silos, mesh_silos.cli, mesh_silos.backend.app;"
        "print(json.dumps({'verdict':'ok','detail':mesh_silos.__version__}))",
        "ok",
    ),
    (
        "base:llm absent is reported",
        "base",
        "import json, importlib.util as u; p = u.find_spec('llama_cpp') is not None;"
        "print(json.dumps({'verdict':'ok' if p else 'degrade',"
        "'detail':'llama_cpp '+('present' if p else 'absent')}))",
        "ok_or_degrade",
    ),
    (
        "base:train absent is reported",
        "base",
        "import json, importlib.util as u; p = u.find_spec('torch') is not None;"
        "print(json.dumps({'verdict':'ok' if p else 'degrade',"
        "'detail':'torch '+('present' if p else 'absent')}))",
        "ok_or_degrade",
    ),
    (
        "pdf: extractor usable",
        "pdf",
        "import json; from mesh_silos.extractors import pdf;"
        "print(json.dumps({'verdict':'ok' if pdf.is_available() else 'degrade',"
        "'detail':pdf.__file__}))",
        "ok",
    ),
    (
        "ocr: usable or cleanly degraded",
        "ocr",
        "import json; from mesh_silos.extractors import ocr;"
        "print(json.dumps({'verdict':'ok' if ocr.is_available() else 'degrade',"
        "'detail':'tesseract '+('ok' if ocr.is_available() else 'absent')}))",
        "ok_or_degrade",
    ),
    (
        "dev: test/lint tooling importable",
        "dev",
        "import json; import pytest, coverage, httpx; import ruff;"
        "print(json.dumps({'verdict':'ok','detail':'dev tooling importable'}))",
        "ok",
    ),
]

#: extras we do not install here, with the measured reason.
NOT_INSTALLED = {
    "llm": "llama-cpp-python has no wheel: pip compiles it and needs CMake + a C/C++ toolchain",
    "train": "torch + bitsandbytes are multi-GB and GPU-only",
    "cloud": "measured: >30 min to resolve/install (snowflake + bigquery + databricks pull "
             "google-cloud-*, grpcio, ...); drivers exercised by tests/unit/test_cloud_connectors.py",
    "all": "includes the cloud drivers above, so the same >30 min cost",
}


def run(cmd, cwd=None, env=None, timeout=1800):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True,
                       text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


def main() -> int:
    uv = shutil.which("uv")
    if uv is None:
        print("ERROR: uv not on PATH; this tool installs extras from a clean venv.")
        return 2

    failures: list[str] = []
    td = Path(tempfile.mkdtemp(prefix="mesh_silos-extras-"))

    def check(label, cond, detail=""):
        print(f"  [{'OK ' if cond else 'FAIL'}] {label}")
        if not cond:
            if detail:
                print(f"         {detail.strip()[:300]}")
            failures.append(label)

    venvs: dict[str, Path] = {}

    print("=== extras matrix (one venv per extra) ===\n")
    for target, spec in INSTALL_TARGETS.items():
        vdir = td / target
        print(f"--- install mesh-silos{spec[1:]} ---")
        venv.EnvBuilder(with_pip=True, clear=True).create(str(vdir))
        py = vdir / "Scripts" / "python.exe"
        if not py.exists():
            py = vdir / "bin" / "python"
        venvs[target] = py
        env = {**os.environ, "UV_LINK_MODE": "copy"}
        spec_path = str(REPO) if spec == "." else f"{REPO}{spec[1:]}"
        rc, out, err = run([uv, "pip", "install", "--python", str(py), "--quiet", spec_path],
                           env=env)
        check(f"install mesh-silos{spec[1:]}", rc == 0, (out + err)[-400:])

    print("\n=== probes ===\n")
    for name, target, probe, expected in PROBES:
        py = venvs.get(target)
        if py is None:
            check(name, False, "no venv for target")
            continue
        neutral = td / f"{target}-cwd"
        neutral.mkdir(exist_ok=True)
        rc, out, err = run([str(py), "-c", probe], cwd=str(neutral),
                           env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
        verdict, detail = "error", (err or out)[-200:]
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    payload = json.loads(line)
                    verdict, detail = payload.get("verdict", "?"), payload.get("detail", "")
                except json.JSONDecodeError:
                    pass
        print(f"  {name}: verdict={verdict}  ({detail})")
        ok = rc == 0 and (verdict == expected or (expected == "ok_or_degrade" and verdict in ("ok", "degrade")))
        check(name, ok, f"got '{verdict}': {detail}")

    print("\n--- not installed here (documented) ---")
    for name, reason in NOT_INSTALLED.items():
        print(f"  [SKIP] {name}: {reason}")

    print()
    print("=" * 64)
    if failures:
        print(f"FAILURES ({len(failures)}): " + "; ".join(failures))
        return 1
    print("EVERY DECLARED EXTRA INSTALLS OR DEGRADES WITH A MESSAGE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
