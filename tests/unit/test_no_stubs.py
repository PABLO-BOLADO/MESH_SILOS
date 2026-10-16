"""The project rule is "no stubs", and this is the gate that enforces it.

`CONTRIBUTING.md` has said "ningún stub; todo funcional" for several versions,
and nothing checked. Prose cannot enforce it and neither can grep: the correct
way to write a template-method hook is `raise NotImplementedError`, and the
correct body for a `Protocol` method is `...`. A rule that flags those is a rule
people disable, which is how a real stub survives next to a loud false positive —
the same failure this repository already records for the compliance controls and
the citation anchors.

So `tools/_audit_stubs.py` classifies by reachability, and this pins it. The
cases below are the ones that make the classification worth having: the same
syntax that must **pass** here and must **fail** there.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
AUDIT = REPO_ROOT / "tools" / "_audit_stubs.py"


def _run_audit(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(AUDIT), *args],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )


class TestTheShippedTreeHasNoStubs(unittest.TestCase):
    def test_no_dead_ends_anywhere_in_mesh_silos(self):
        proc = _run_audit()
        self.assertEqual(
            proc.returncode, 0,
            "the tree contains stub-shaped code:\n"
            f"{proc.stdout}\n{proc.stderr}\n"
            "Fix the finding, or add it to ALLOWED_PLACEHOLDERS with the reason "
            "written down — the point is that a reader can tell a deliberate "
            "marker from an unfinished function.",
        )

    def test_the_audit_does_not_crash_on_its_own_output(self):
        # It did, on cp1252: the report uses an em dash and the Windows console
        # cannot encode it, so the first run with findings died with a
        # UnicodeEncodeError instead of printing them. A checker that cannot
        # print its findings is a checker nobody runs.
        for args in ((), ("--all",), ("--json",)):
            proc = _run_audit(*args)
            self.assertNotIn("UnicodeEncodeError", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)


class TestTheAuditTellsTheLegitimateCasesApart(unittest.TestCase):
    """The classification must not be a spelling check.

    Each fragment here is written to a temporary module and scanned. Asserting
    that `raise NotImplementedError` passes *and* that an unoverridden one
    fails is the whole contract: it is one line of syntax in both cases.
    """

    def _scan(self, body: str) -> tuple[int, str]:
        with __import__("tempfile").TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "probe.py").write_text(body, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(AUDIT), "--scan", str(root)],
                cwd=REPO_ROOT, capture_output=True, text=True,
            )
        return proc.returncode, proc.stdout + proc.stderr

    def test_a_protocol_method_is_not_a_stub(self):
        rc, out = self._scan(
            "from typing import Protocol\n"
            "class P(Protocol):\n"
            "    def run(self) -> None: ...\n"
        )
        self.assertEqual(rc, 0, out)

    def test_an_overridden_hook_is_not_a_stub(self):
        rc, out = self._scan(
            "class Base:\n"
            "    def hook(self):\n"
            "        raise NotImplementedError\n"
            "class Impl(Base):\n"
            "    def hook(self):\n"
            "        return 1\n"
        )
        self.assertEqual(rc, 0, out)

    def test_an_unoverridden_empty_function_is_a_stub(self):
        rc, out = self._scan("def orphan() -> None:\n    pass\n")
        self.assertEqual(rc, 1, out)
        self.assertIn("dead-end", out)

    def test_an_unoverridden_notimplementederror_is_a_stub(self):
        rc, out = self._scan(
            "class Only:\n"
            "    def missing(self):\n"
            "        raise NotImplementedError\n"
        )
        self.assertEqual(rc, 1, out)
        self.assertIn("dead-end", out)

    def test_a_phantom_export_is_a_stub_adjacent_defect(self):
        rc, out = self._scan('__all__ = ["ghost"]\n')
        self.assertEqual(rc, 1, out)
        self.assertIn("phantom-export", out)

    def test_a_lazily_resolved_export_is_not_a_phantom(self):
        # `mesh_silos.backend` declares its submodules in `__all__` and resolves
        # them through PEP 562. Without this allowance the audit would demand
        # eager imports of the FastAPI app on `import mesh_silos.backend`.
        rc, out = self._scan(
            "import importlib\n"
            '__all__ = ["worker"]\n'
            "def __getattr__(name):\n"
            "    return importlib.import_module(f'{__name__}.{name}')\n"
        )
        self.assertEqual(rc, 0, out)


if __name__ == "__main__":
    unittest.main()
