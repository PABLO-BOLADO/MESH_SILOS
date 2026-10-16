"""The documentation-citation gate: it must fail on a bad citation (K2).

``tools/_verify_doc_citations.py`` exists to catch a ``file:line`` citation in a
living document that no longer resolves. A gate that only ever passes is worth
nothing, so what is pinned here is the **negative** direction:

* a citation to a file that does not exist fails;
* a citation to a line past the end of the file fails;
* a citation to a blank line fails;
* a ``path::symbol`` citation whose symbol is not defined fails;
* a document with citations that is classified neither LIVE nor POINT_IN_TIME
  fails — so a new document forces the decision rather than defaulting to
  "unchecked".

And the positive direction, so the exemptions cannot grow silently: the two
classifications are disjoint, every point-in-time entry names a real document,
and the whole gate is green on the tree as it stands.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def gate():
    """Load ``tools/_verify_doc_citations.py`` as a module (it is a script)."""
    path = REPO / "tools" / "_verify_doc_citations.py"
    name = "_verify_doc_citations_under_test"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


class TestItCatchesBadCitations:
    def test_a_missing_file_is_a_problem(self, gate):
        problems = gate.check_text("see `mesh_silos/does_not_exist.py:1`", doc="X.md")
        assert any("does not exist" in p for p in problems), problems

    def test_a_line_past_the_end_is_a_problem(self, gate):
        problems = gate.check_text("see `mesh_silos/core.py:9999999`", doc="X.md")
        assert any("has only" in p for p in problems), problems

    def test_a_blank_line_is_a_problem(self, gate):
        """Line 1 of every Python file in the tree is the only reliably blank line."""
        # Find a file whose first line is blank, or skip.
        target = REPO / "mesh_silos" / "core.py"
        lines = target.read_text(encoding="utf-8").splitlines()
        blank = next((i for i, ln in enumerate(lines, 1) if not ln.strip()), None)
        if blank is None:  # pragma: no cover - core.py always has blank lines
            pytest.skip("no blank line to test against")
        problems = gate.check_text(f"see `mesh_silos/core.py:{blank}`", doc="X.md")
        assert any("blank line" in p for p in problems), problems

    def test_a_bogus_symbol_is_a_problem(self, gate):
        problems = gate.check_text(
            "see `mesh_silos/core.py::ThisIsNotDefinedAnywhere`", doc="X.md"
        )
        assert any("does not define" in p for p in problems), problems

    def test_a_real_symbol_is_not_a_problem(self, gate):
        assert gate.check_text("see `mesh_silos/core.py::CandidatePair`", doc="X.md") == []

    def test_an_unclassified_document_with_citations_fails(self, gate, tmp_path, monkeypatch):
        """A new doc with a citation must be classified, not silently skipped."""
        docs = tmp_path / "docs"
        docs.mkdir()
        (docs / "BRAND_NEW.md").write_text("see `mesh_silos/core.py:1`\n", encoding="utf-8")
        monkeypatch.setattr(gate, "DOCS", docs)
        problems = gate.all_problems()
        assert any("neither LIVE nor" in p for p in problems), problems

    def test_a_non_python_reference_is_not_a_citation_to_check(self, gate):
        # LICENSE / pyproject.toml have no line to verify; only .py is checked.
        assert gate.check_text("see `LICENSE` and `pyproject.toml`", doc="X.md") == []


class TestTheClassificationsAreHonest:
    def test_the_two_sets_are_disjoint(self, gate):
        overlap = set(gate.LIVE_DOCS) & set(gate.POINT_IN_TIME_DOCS)
        assert overlap == set(), f"a document is both live and point-in-time: {overlap}"

    def test_every_point_in_time_entry_exists_and_says_why(self, gate):
        for name, reason in gate.POINT_IN_TIME_DOCS.items():
            assert (REPO / "docs" / name).is_file(), f"{name} is exempt but does not exist"
            assert reason.strip(), f"{name} is exempt with no reason"

    def test_every_live_document_exists(self, gate):
        for name in gate.LIVE_DOCS:
            assert (REPO / "docs" / name).is_file(), f"{name} is live but does not exist"

    def test_the_gate_is_green_on_the_tree(self, gate):
        """The whole point: the shipped tree passes its own gate."""
        assert gate.all_problems() == [], "\n".join(gate.all_problems())
