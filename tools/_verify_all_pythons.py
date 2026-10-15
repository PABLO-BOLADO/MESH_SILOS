"""Run the suite on every supported CPython and report one line each.

The classifiers and ``requires-python`` claim 3.11 through 3.14, and the CI
matrix is meant to prove it — but a GitHub Actions runner has never
executed here, so the claim rested on a matrix nobody ran. This tool
closes that locally: it builds one venv per interpreter, installs the
project the same way CI does, runs the whole suite, and prints the summary
line for each.

It is deliberately a manual gate, not part of ``tools/ci.py``: four venvs
and four full-suite runs are far too slow for every push.

Interpreters are resolved through ``uv`` (``uv venv --python 3.12``), so
the tool does not hard-code install paths. A version uv cannot provide is
reported as MISSING rather than silently skipped.

Run:  python tools/_verify_all_pythons.py
Env:  MESH_SWEEP_VENVS=<dir>  reuse a venv root (default: a temp dir)
      MESH_SWEEP_PYTHONS=3.11,3.12,3.13,3.14   override the list
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DEFAULT_PYTHONS = ("3.11", "3.12", "3.13", "3.14")

#: Matches pytest's final summary, e.g. "1330 passed, 21 skipped ...".
_SUMMARY = re.compile(r"(\d+) passed(?:, (\d+) failed)?")


def run(cmd, cwd=None, env=None, timeout=5400):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True,
                       text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


def _summary(stdout: str) -> str:
    for line in reversed(stdout.splitlines()):
        if " passed" in line or " failed" in line or " error" in line:
            return line.strip()
    return "(no summary line)"


def _failures(stdout: str, limit: int = 12) -> list[str]:
    """The ``FAILED ...`` / ``ERROR ...`` lines pytest prints at the end.

    A sweep that reports only "1 failed" and then passes on re-run leaves
    the reason lost -- which is exactly how the 2026-10-08 flake became an
    unanswerable question (see docs/LOOSE_ENDS.md). Capture the name every
    time; a red run that cannot say *what* is red is not a gate.
    """
    out = [ln.strip() for ln in stdout.splitlines()
           if ln.startswith("FAILED ") or ln.startswith("ERROR ")]
    return out[:limit]


def main() -> int:
    uv = shutil.which("uv")
    if uv is None:
        print("ERROR: uv not on PATH; needed to provision the interpreters.")
        return 2

    versions = os.environ.get("MESH_SWEEP_PYTHONS")
    pythons = tuple(v.strip() for v in versions.split(",")) if versions else DEFAULT_PYTHONS

    root = Path(os.environ.get("MESH_SWEEP_VENVS")
                or tempfile.mkdtemp(prefix="mesh_silos-pysweep-"))
    root.mkdir(parents=True, exist_ok=True)
    print(f"venv root: {root}\n")

    base_env = {**os.environ, "UV_LINK_MODE": "copy"}
    results: list[tuple[str, bool, str]] = []

    for ver in pythons:
        print(f"=== python {ver} ===")
        vdir = root / f"py{ver.replace('.', '')}"
        py = vdir / "Scripts" / "python.exe"
        if not py.exists():
            py = vdir / "bin" / "python"

        if not py.exists():
            rc, out, err = run([uv, "venv", str(vdir), "--python", ver], env=base_env)
            if rc != 0:
                print(f"  [MISSING] uv could not provide {ver}: {(err or out)[-200:]}")
                results.append((ver, False, "interpreter unavailable"))
                continue
            if not py.exists():
                py = vdir / "Scripts" / "python.exe"
                if not py.exists():
                    py = vdir / "bin" / "python"

        # Install the same way CI does, plus the GGUF tooling the suite
        # imports when present.
        t0 = time.time()
        rc, out, err = run(
            [uv, "pip", "install", "--python", str(py), "--quiet",
             "-e", f"{REPO}[dev]"],
            env=base_env,
        )
        if rc != 0:
            print(f"  [FAIL] install failed: {(err or out)[-300:]}")
            results.append((ver, False, "install failed"))
            continue
        install_s = int(time.time() - t0)

        t0 = time.time()
        rc, out, err = run(
            [str(py), "-m", "pytest", "tests", "-q", "--no-header",
             "-p", "no:cacheprovider"],
            cwd=str(REPO),
            env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
        )
        suite_s = int(time.time() - t0)
        summary = _summary(out + err)
        ok = rc == 0
        print(f"  [{'OK ' if ok else 'FAIL'}] {summary}  (install {install_s}s, suite {suite_s}s)")
        if not ok:
            for line in _failures(out + err):
                print(f"         {line}")
        results.append((ver, ok, summary))

    print("\n" + "=" * 64)
    for ver, ok, summary in results:
        print(f"  {ver:<6} {'PASS' if ok else 'FAIL'}  {summary}")
    failed = [v for v, ok, _ in results if not ok]
    if failed:
        print(f"\nFAILED on: {', '.join(failed)}")
        return 1
    print(f"\nTHE SUITE PASSES ON {', '.join(v for v, _, _ in results)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
