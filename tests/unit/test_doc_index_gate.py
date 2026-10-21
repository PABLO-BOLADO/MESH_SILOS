"""The documentation-index gate: it must fail on what it claims to find (G2).

A gate that only ever passes is indistinguishable from a gate that does nothing.
This one exists because three audits were committed and linked from nowhere —
every citation inside them resolved, so the citation gate was green while nobody
could reach the documents. The negative cases are therefore the point: an
unreachable document must fail, and a link to a file that is not there must fail.

The scan is exercised against a temporary tree rather than the repository, so the
tests keep testing the *gate* after somebody fixes the repository.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(name: str, filename: str):
    """Load a `tools/` script by path, the convention the other gate tests use."""
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


@pytest.fixture()
def gate():
    return _load("_doc_index_gate", "_verify_doc_index.py")


def _tree(gate, tmp_path: Path, *, readme: str, docs: dict[str, str]):
    """Point the gate at a synthetic repository."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    for name, body in docs.items():
        (tmp_path / "docs" / name).write_text(body, encoding="utf-8")
    gate.REPO = tmp_path
    gate.DOCS = tmp_path / "docs"
    gate.ENTRY = tmp_path / "README.md"
    return tmp_path


class TestItPassesOnAWellLinkedTree:
    def test_every_document_linked_and_no_dead_target(self, gate, tmp_path):
        _tree(gate, tmp_path, readme="[one](docs/ONE.md)",
              docs={"ONE.md": "[back](../README.md)\n"})
        assert gate.main([]) == 0

    def test_an_external_link_is_not_a_dead_link(self, gate, tmp_path):
        _tree(gate, tmp_path,
              readme="[w](https://example.org/x) [m](mailto:a@b.c) [one](docs/ONE.md)\n",
              docs={"ONE.md": "# one\n"})
        assert gate.main([]) == 0


class TestItFailsOnWhatItClaims:
    def test_a_document_reachable_from_nowhere_fails(self, gate, tmp_path, capsys):
        _tree(gate, tmp_path, readme="# readme\n",
              docs={"ORPHAN.md": "# nobody links me\n"})
        assert gate.main([]) == 1
        assert "ORPHAN" in capsys.readouterr().err

    def test_a_link_to_a_missing_file_fails(self, gate, tmp_path, capsys):
        _tree(gate, tmp_path, readme="[gone](docs/GONE.md) [one](docs/ONE.md)\n",
              docs={"ONE.md": "# one\n"})
        assert gate.main([]) == 1
        assert "DEAD LINK" in capsys.readouterr().err

    def test_a_cycle_of_orphans_is_still_an_orphan(self, gate, tmp_path, capsys):
        """Two documents that link to each other are not reachable from anywhere."""
        _tree(gate, tmp_path, readme="# readme\n",
              docs={"A.md": "[b](B.md)\n", "B.md": "[a](A.md)\n"})
        assert gate.main([]) == 1
        err = capsys.readouterr().err
        assert "ORPHAN docs/A.md" in err and "ORPHAN docs/B.md" in err

    def test_the_pass_line_names_the_numbers(self, gate, tmp_path, capsys):
        _tree(gate, tmp_path, readme="[one](docs/ONE.md)\n", docs={"ONE.md": "# one\n"})
        assert gate.main([]) == 0
        assert "1 documents, every one reachable, 0 dead links" in capsys.readouterr().out


class TestTheRealTree:
    def test_the_repository_itself_passes(self):
        module = _load("_doc_index_gate_real", "_verify_doc_index.py")
        assert module.main([]) == 0, "the repository has an orphan or a dead link"
