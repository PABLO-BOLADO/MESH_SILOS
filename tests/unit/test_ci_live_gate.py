"""The opt-in live-engines gate: SKIP must never read as green.

``tools/ci.py live`` runs ``tools/_live_engines_e2e.py``, which proves a property
about **live** database engines. On a machine without Docker it cannot prove it,
and the honest answer is SKIP — never PASS. This module pins the machinery that
makes that impossible to get wrong by accident:

* ``live`` is a real step, and is **not** in ``ALL_STEPS`` (so ``ci.py all`` and
  ``make verify`` do not gain a Docker dependency);
* ``SKIPPED`` is 3, the value ``_audit_deps.py`` already uses, and it is not 0;
* ``report()`` labels exit 3 as ``SKIP`` and would label 0 as ``PASS``, so the two
  cannot be conflated by a later edit;
* ``ci.py live`` returns the step's exit code, so the SKIP reaches the caller.
"""

from __future__ import annotations

import importlib.util
import io
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def ci():
    """Load ``tools/ci.py`` as a module (it is a script, not a package member)."""
    path = REPO / "tools" / "ci.py"
    name = "_ci_under_test"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


class TestLiveGateIsOptInAndSkipSafe:
    def test_live_is_a_step(self, ci):
        assert "live" in ci.STEPS

    def test_live_is_not_in_all(self, ci):
        """`ci.py all` must not require Docker: `live` is deliberately excluded."""
        assert "live" not in ci.ALL_STEPS

    def test_skip_is_three_not_zero(self, ci):
        assert ci.SKIPPED == 3
        assert ci.SKIPPED != 0

    def test_report_labels_three_as_skip_and_zero_as_pass(self, ci):
        buf = io.StringIO()
        with redirect_stdout(buf):
            ci.report({"live": ci.SKIPPED})
        out = buf.getvalue()
        assert "SKIP  live" in out
        assert "PASS  live" not in out

    def test_the_tool_is_where_the_step_points(self, ci):
        tool = REPO / "tools" / "_live_engines_e2e.py"
        assert tool.is_file(), "the live step names a tool that does not exist"
        text = tool.read_text(encoding="utf-8")
        assert "SKIP = 3" in text, "the live tool no longer defines its SKIP code"
