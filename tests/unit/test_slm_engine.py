"""The engine seam: baked engine preferred, installed fallback, honest error.

The reasoner runs llama.cpp in-process. The engine can be *baked* into the
package (a release build vendors the ctypes runtime under
``silos_mesh/slm/engine/vendor/llama_cpp``) or come from the ``[llm]`` extra.
``silos_mesh.slm.engine`` is the seam that picks between them.

Measured 2026-10-15, and the reason this module exists: the vendored package
uses **absolute** internal imports (``from llama_cpp._ctypes_extensions import
...``). A copy under any other name therefore only *looks* self-contained —
its internals silently resolve to whatever ``llama_cpp`` is installed. The
loader prepends ``vendor/`` to ``sys.path`` so ``import llama_cpp`` reaches
the baked copy; these tests pin that decision without needing the real engine.
"""

from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from unittest import mock

from silos_mesh.slm import engine as engine_pkg


class TestBakedEngineDetection(unittest.TestCase):

    def test_absent_when_no_vendor_dir(self):
        with mock.patch.object(engine_pkg, "_VENDOR_DIR",
                               Path("/nonexistent/silos-engine")):
            self.assertFalse(engine_pkg.baked_engine_available())

    def test_present_when_vendor_holds_the_package(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td) / "llama_cpp"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("Llama = object\n", encoding="utf-8")
            with mock.patch.object(engine_pkg, "_VENDOR_DIR", Path(td)):
                self.assertTrue(engine_pkg.baked_engine_available())


class TestLoadLlamaClass(unittest.TestCase):

    def _restore_llama_modules(self, saved_modules, saved_path):
        # Undo anything the loader did to process-global state.
        for name in ("llama_cpp",):
            sys.modules.pop(name, None)
        sys.modules.update(saved_modules)
        sys.path[:] = saved_path

    def test_prefers_the_baked_engine_and_loads_it_from_the_package(self):
        """A vendored copy must be imported from vendor/, not site-packages."""
        import tempfile

        saved_modules = {
            k: v for k, v in sys.modules.items() if k == "llama_cpp" or k.startswith("llama_cpp.")
        }
        saved_path = list(sys.path)
        try:
            with tempfile.TemporaryDirectory() as td:
                pkg = Path(td) / "llama_cpp"
                pkg.mkdir()
                (pkg / "__init__.py").write_text(
                    "class Llama:\n    ORIGIN = 'baked'\n", encoding="utf-8"
                )
                with mock.patch.object(engine_pkg, "_VENDOR_DIR", Path(td)):
                    cls = engine_pkg.load_llama_class()
                    self.assertEqual(cls.ORIGIN, "baked")
                    mod = importlib.import_module("llama_cpp")
                    self.assertEqual(Path(mod.__file__).resolve().parent, pkg.resolve())
                    self.assertTrue(str(Path(td)) in sys.path)
        finally:
            self._restore_llama_modules(saved_modules, saved_path)

    def test_falls_back_to_the_installed_dependency(self):
        """No baked engine, but llama_cpp importable -> use the dependency."""
        try:
            import llama_cpp  # noqa: F401
        except ImportError:  # pragma: no cover - host without the extra
            self.skipTest("llama-cpp-python is not installed on this host")
        saved_path = list(sys.path)
        try:
            with mock.patch.object(engine_pkg, "_VENDOR_DIR",
                                   Path("/nonexistent/silos-engine")):
                cls = engine_pkg.load_llama_class()
            self.assertTrue(hasattr(cls, "__call__") or cls is not None)
        finally:
            sys.path[:] = saved_path

    def test_raises_an_actionable_error_when_there_is_no_engine(self):
        """Neither baked nor installed -> ImportError naming both fixes."""
        saved = sys.modules.get("llama_cpp")

        class _BlockLlama:
            def find_spec(self, name, path=None, target=None):
                if name == "llama_cpp" or name.startswith("llama_cpp."):
                    raise ImportError("blocked for test")
                return None

        blocker = _BlockLlama()
        sys.meta_path.insert(0, blocker)
        sys.modules.pop("llama_cpp", None)
        try:
            with mock.patch.object(engine_pkg, "_VENDOR_DIR",
                                   Path("/nonexistent/silos-engine")):
                with self.assertRaises(ImportError) as ctx:
                    engine_pkg.load_llama_class()
            msg = str(ctx.exception)
            self.assertIn("silos-mesh[llm]", msg)
            self.assertIn("vendor/llama_cpp", msg)
        finally:
            sys.meta_path.remove(blocker)
            if saved is not None:
                sys.modules["llama_cpp"] = saved


if __name__ == "__main__":
    unittest.main()
