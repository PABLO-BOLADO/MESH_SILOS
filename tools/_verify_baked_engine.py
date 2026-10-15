#!/usr/bin/env python3
"""Verify a baked engine on whatever platform this runs on.

Run it after ``tools/vendor_llm_engine.py`` to prove the engine is (a) present
inside the package, (b) the copy that actually loads, and (c) loadable — the
last is a real check because importing the vendored ``llama_cpp`` is what makes
ctypes open the platform's shared libraries (Windows ``*.dll``, Linux ``*.so``,
macOS ``*.dylib``). A missing or mismatched library fails here.

Run it on ubuntu / macos / windows, so the same claim is checked on every
platform MESH_SILOS ships. There is no hosted CI to do it for you.

    python tools/_verify_baked_engine.py            # engine only
    python tools/_verify_baked_engine.py --model m.gguf   # + one inference

Exit 0 on success; non-zero with a reason otherwise.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from mesh_silos.slm import engine as engine_pkg  # noqa: E402


def _fail(msg: str) -> int:
    print(f"[baked-engine] FAIL: {msg}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", type=Path, default=None,
                    help="also run one inference with this GGUF")
    args = ap.parse_args(argv)

    print(f"[baked-engine] platform: {sys.platform} / py{sys.version_info.major}.{sys.version_info.minor}")

    if not engine_pkg.baked_engine_available():
        return _fail("no baked engine: run `python tools/vendor_llm_engine.py` first")

    # (a) the class loads, and (b) it comes from the vendored tree.
    load_llama_class = engine_pkg.load_llama_class
    Llama = load_llama_class()

    import llama_cpp

    origin = Path(llama_cpp.__file__).resolve()
    vendor = (REPO / "mesh_silos" / "slm" / "engine" / "vendor").resolve()
    if vendor not in origin.parents:
        return _fail(f"llama_cpp loaded from {origin}, not the vendored copy under {vendor}")
    print(f"[baked-engine] engine loaded from: {origin}")

    # (c) import success above means the shared libraries resolved. Be explicit.
    libs = sorted((vendor / "llama_cpp" / "lib").glob("*.dll")) \
        + sorted((vendor / "llama_cpp" / "lib").glob("*.so")) \
        + sorted((vendor / "llama_cpp" / "lib").glob("*.dylib")) \
        + sorted((vendor / "llama_cpp" / "lib").glob("*.so.*"))
    if not libs:
        return _fail("no shared libraries vendored under vendor/llama_cpp/lib")
    print(f"[baked-engine] shared libraries present: {len(libs)} "
          f"(e.g. {libs[0].name})")

    if not hasattr(Llama, "__init__"):
        return _fail("the loaded class has no constructor")

    # Optional: a real inference, when a model is supplied.
    if args.model is not None:
        if not args.model.is_file():
            return _fail(f"model not found: {args.model}")
        from mesh_silos.slm.reasoner import SemanticReasoner

        r = SemanticReasoner(model_path=str(args.model), n_ctx=1024, n_threads=4, lazy=False)
        v = r.reason(
            {"silo": "a", "asset": "a", "column": "dni", "header": "dni",
             "ctype": "nif_es", "samples": ("12345678A",)},
            {"silo": "b", "asset": "b", "column": "nif", "header": "NIF",
             "ctype": "nif_es", "samples": ("12.345.678-A",)},
        )
        print(f"[baked-engine] inference verdict: {v.verdict}")

    print("[baked-engine] OK: the engine is baked in and loads from the package "
          "on this platform.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
