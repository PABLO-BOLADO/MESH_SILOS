"""The GGUF inference engine — baked in when present, else an installed dep.

SILOS runs the semantic reasoner in-process via llama.cpp. That engine can
reach the process in one of two ways, and this package is the seam between
them:

* **Baked** — a release build vendors the ``llama_cpp`` runtime (pure-Python
  ctypes over ``lib/*`` shared libraries) under ``vendor/llama_cpp/``, so an
  installed program carries its engine *inside it* and needs no extra package.
  Run ``python tools/vendor_llm_engine.py`` (or build the standalone folder)
  to populate it.
* **Installed** — the ``llama-cpp-python`` wheel from the ``[llm]`` extra,
  which is a ``py3-none-<platform>`` ctypes wheel and needs no compiler.

Why the vendored copy keeps the name ``llama_cpp``
--------------------------------------------------
The package's own modules import each other **absolutely**
(``from llama_cpp._ctypes_extensions import ...``). A copy placed under any
other name therefore only *appears* to work while the real package is also
installed — its internals silently resolve to site-packages. Measured
2026-10-15: with the dependency blocked and the copy renamed, the vendored
``__init__`` still tried ``import llama_cpp``. So the loader instead puts the
``vendor/`` directory at the FRONT of ``sys.path`` and imports ``llama_cpp``:
every absolute import then resolves to the baked copy, and the engine is
genuinely independent of what is or is not installed.

``load_llama_class()`` returns whichever is available, preferring the baked
one, so a self-contained build never silently picks up a different version
from ``site-packages``.

Nothing here imports llama.cpp at module import time: the import is lazy, so
the whole of SILOS — connectors, weave, compliance — works on a host with no
engine at all, and the reasoner degrades to ``ReasonerUnavailable``.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

#: Where a release build drops the vendored runtime.
_VENDOR_DIR = Path(__file__).resolve().parent / "vendor"
#: The top-level import name the vendored runtime is expected under.
_ENGINE_NAME = "llama_cpp"


def baked_engine_available() -> bool:
    """True when the engine has been vendored into the package."""
    return (_VENDOR_DIR / _ENGINE_NAME / "__init__.py").is_file()


def _prepend_vendor_path() -> None:
    """Make ``import llama_cpp`` resolve to the baked copy, not site-packages."""
    vendor = str(_VENDOR_DIR)
    if vendor in sys.path:
        sys.path.remove(vendor)
    sys.path.insert(0, vendor)


def load_llama_class():
    """Return the ``Llama`` class — baked engine first, installed second.

    Raises :class:`ImportError` with an actionable message when neither is
    present; the reasoner turns that into ``ReasonerUnavailable``.
    """
    if baked_engine_available():
        _prepend_vendor_path()
        # Drop a stale top-level module so the vendored copy is what loads.
        sys.modules.pop(_ENGINE_NAME, None)
        mod = importlib.import_module(_ENGINE_NAME)
        return mod.Llama
    try:
        from llama_cpp import Llama  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - depends on the host
        raise ImportError(
            "no GGUF inference engine available: neither a baked engine "
            "(silos_mesh/slm/engine/vendor/llama_cpp) nor the "
            "`llama-cpp-python` dependency is installed. Install the extra "
            "with `pip install 'silos-mesh[llm]'`, or build a distribution "
            "that bakes the engine."
        ) from exc
    return Llama


__all__ = ["baked_engine_available", "load_llama_class"]
