#!/usr/bin/env python3
"""Bake the GGUF inference engine (and optionally a model) into the package.

What "baked in" means here, and why it is cheap
-----------------------------------------------
``llama-cpp-python`` 0.3.x is *not* a compiled CPython extension any more:
it is a pure-Python ctypes binding over a handful of shared libraries
(``lib/llama.dll``, ``lib/ggml*.dll``, …). Measured on the maintainer host:
the whole runtime is ~12 MB, of which the shared libraries are ~6 MB. So the
*engine* is genuinely ultralight and can be copied into the program, which is
what this tool does. The heavy part has always been the *model*, not the
engine — a 1.7 B Q4 GGUF is ~1 GB.

Usage::

    python tools/vendor_llm_engine.py                 # engine only (~12 MB)
    python tools/vendor_llm_engine.py --model m.gguf  # engine + weights
    python tools/vendor_llm_engine.py --clean         # remove what it baked

It copies:

    <site-packages>/llama_cpp/  ->  mesh_silos/slm/engine/_llama_cpp/
    <model.gguf>                ->  mesh_silos/slm/engine/model/<name>.gguf

Both destinations are gitignored and are declared as package data in
``pyproject.toml``, so a wheel/standalone build that runs this first ships a
program whose reasoner works with nothing else installed.

This tool is meant for the RELEASE pipeline. It does not download anything:
point ``--model`` at a GGUF you already have (or run ``mesh_silos model download``
first). It refuses to run if the host has no ``llama_cpp`` to vendor.
"""

from __future__ import annotations

import argparse
import importlib.util
import shutil
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ENGINE_DIR = REPO / "mesh_silos" / "slm" / "engine"
# The vendored package KEEPS the name `llama_cpp`: its own modules import each
# other absolutely (`from llama_cpp._ctypes_extensions import ...`), so a copy
# under any other name only works while the real package is installed too. The
# loader prepends `vendor/` to sys.path, so `import llama_cpp` finds this copy.
VENDORED = ENGINE_DIR / "vendor" / "llama_cpp"
MODEL_DIR = ENGINE_DIR / "model"

#: Never worth copying: bytecode caches and metadata.
_SKIP = {"__pycache__", ".dist-info", ".egg-info"}


def _source_package() -> Path:
    spec = importlib.util.find_spec("llama_cpp")
    if spec is None or not spec.origin:
        raise SystemExit(
            "llama_cpp is not installed, so there is nothing to bake. "
            "Install it first: pip install 'mesh-silos[llm]'"
        )
    return Path(spec.origin).resolve().parent


def _dir_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def vendor_engine() -> int:
    src = _source_package()
    if VENDORED.exists():
        shutil.rmtree(VENDORED)
    VENDORED.mkdir(parents=True)
    copied = 0
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        if any(part in _SKIP for part in rel.parts):
            continue
        dest = VENDORED / rel
        if item.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dest)
            copied += 1
    size = _dir_size(VENDORED)
    print(f"[vendor] engine: {src} -> {VENDORED.relative_to(REPO)} "
          f"({copied} files, {size / 1_048_576:.1f} MB)")
    return 0


def vendor_model(model: Path) -> int:
    if not model.is_file():
        raise SystemExit(f"model not found: {model}")
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    dest = MODEL_DIR / model.name
    shutil.copy2(model, dest)
    print(f"[vendor] model:  {model} -> {dest.relative_to(REPO)} "
          f"({dest.stat().st_size / 1_048_576:.1f} MB)")
    return 0


def clean() -> int:
    removed = False
    for d in (ENGINE_DIR / "vendor", MODEL_DIR):
        if d.exists():
            _rmtree_tolerant(d)
            print(f"[vendor] removed {d.relative_to(REPO)}")
            removed = True
    if not removed:
        print("[vendor] nothing baked; nothing to remove")
    return 0


def _rmtree_tolerant(path: Path, attempts: int = 5) -> None:
    """Remove a tree, retrying around Windows file locks.

    A vendored ``lib/*.dll`` can be held briefly by the OS or a scanner
    (WinError 5), and ``--clean`` used to die on it. Retry, then leave the
    remainder with a clear note rather than raising mid-clean.
    """
    last: OSError | None = None
    for _ in range(attempts):
        try:
            shutil.rmtree(path)
            return
        except OSError as exc:  # WinError 5/32: in use
            last = exc
            time.sleep(0.4)
    shutil.rmtree(path, ignore_errors=True)
    if path.exists():
        print(f"[vendor] WARNING: could not fully remove {path} "
              f"({last}); a file may be locked by another process. Close it "
              f"and re-run --clean.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", type=Path, default=None,
                    help="GGUF to bake in (default: engine only, no weights)")
    ap.add_argument("--clean", action="store_true",
                    help="remove the vendored engine and model; bake nothing")
    args = ap.parse_args(argv)

    if args.clean:
        return clean()

    rc = vendor_engine()
    if args.model is not None:
        rc |= vendor_model(args.model)
    print("[vendor] done. A wheel/standalone built now carries the engine "
          + ("and the model. " if args.model else "(no weights). ")
          + "The reasoner prefers it automatically.")
    return rc


if __name__ == "__main__":
    sys.exit(main())
