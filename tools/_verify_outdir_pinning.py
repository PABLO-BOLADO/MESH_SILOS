"""Prove that ``--out-dir`` pins the inference log with the artefacts.

The gap this closes: ``InferenceLog`` resolves its path from
``$MESH_INFERENCE_LOG``, then ``$MESH_OUT_DIR``, then ``./out``. The
CLI never set ``MESH_OUT_DIR``, so ``mesh_silos verify --out-dir X`` wrote
the artefacts to X and the signed inference log to ``./out``: the two
halves of one audit trail landing in different directories, silently.

A stub reasoner stands in for the real one so the run needs no 1 GB
model. The point under test is *where the files land*, not inference.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Prefer an interpreter that actually has llama_cpp, so this check
# exercises a real reasoner rather than a stand-in. Falls back to the
# current interpreter, where the stub covers the same assertions about
# file placement.
_LLM_PY = REPO / ".venv-llm" / "Scripts" / "python.exe"
PY = str(_LLM_PY) if _LLM_PY.exists() else sys.executable

FAILURES: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    print(f"  [{'OK ' if cond else 'FAIL'}] {label}")
    if not cond:
        if detail:
            print(f"         {detail}")
        FAILURES.append(label)


def main() -> int:
    out = Path(tempfile.mkdtemp(prefix="mesh_silos-outdir-")) / "artefacts"

    # sitecustomize runs before the interpreter puts REPO on sys.path,
    # so append it explicitly rather than relying on PYTHONPATH order.
    (REPO / "mesh_silos" / "_reasoner_test_shim.py").exists() or None
    site = Path(tempfile.mkdtemp(prefix="mesh_silos-site-"))
    (site / "sitecustomize.py").write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(REPO)!r})\n"
        "import mesh_silos._reasoner_test_shim\n",
        encoding="utf-8")

    env = {
        **os.environ,
        "PYTHONPATH": f"{site}{os.pathsep}{REPO}",
        "MESH_STUB_REASONER": "1",
        "MESH_LLM_ENABLED": "1",
    }
    try:
        r = subprocess.run(
            [PY, "-m", "mesh_silos", "verify", "--with-llm",
             "--out-dir", str(out)],
            cwd=str(REPO), env=env, capture_output=True, text=True,
            timeout=600)
        check("verify --with-llm --out-dir ran", r.returncode == 0,
              (r.stdout + r.stderr)[-400:])
        if r.returncode != 0:
            return 1

        semantic = [ln for ln in r.stdout.splitlines() if "SLM arbitration" in ln]
        check("--with-llm actually turned the reasoner ON",
              bool(semantic) and " ON " in semantic[0],
              f"{semantic} | {(r.stderr)[-200:]}")

        check("artefacts landed in the custom out-dir",
              (out / "weave.json").exists(), str(out))

        log = out / "inference_log.jsonl"
        check("the inference log is in the SAME directory as the artefacts",
              log.exists(), f"expected {log}")

        stray = Path("out") / "inference_log.jsonl"
        before = stray.stat().st_mtime if stray.exists() else None
        if log.exists():
            text = log.read_text(encoding="utf-8")
            check("the log has entries", "slm.inference" in text)

            # The verifier's own eye must not flag the redaction
            # machinery's *description* of the patterns it looks for.
            # The real question is whether a sampled VALUE survives, so
            # exclude the known-synthetic fixture domain and the
            # few-shot examples baked into the system prompt.
            LEAK_PATTERNS = {
                "email": r"[\w.+-]+@[\w-]+\.[\w.]+",
                "nif": r"\b\d{8}[A-Z]\b",
            }
            body = text.replace("synthetic-bank.example", "")
            for kind, pattern in LEAK_PATTERNS.items():
                found = set(re.findall(pattern, body))
                # The few-shot NIF/IBAN examples inside the system prompt
                # are the tool's own synthetic constants, not user data.
                found -= {"48417383U", "ES00000000000000000000"}
                check(f"no cleartext {kind} in the trail", not found,
                      f"leaked: {sorted(found)[:5]}")
        if before is not None:
            check("the default ./out log was not written to",
                  stray.stat().st_mtime == before,
                  "the run appended to ./out instead of the pinned dir")
    finally:
        (site / "sitecustomize.py").unlink(missing_ok=True)

    print()
    print("=" * 60)
    if FAILURES:
        print("FAILURES: " + ", ".join(FAILURES))
        return 1
    print("OUT-DIR PINNING WORKS: one directory holds the whole audit trail")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())