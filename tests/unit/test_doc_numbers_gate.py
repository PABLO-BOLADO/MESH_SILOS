"""The prose-number gate: it must find what it claims to find (B12).

A gate that only ever passes is indistinguishable from a gate that does nothing,
so most of this module is about the *negative* case: a number that disagrees with
its source must fail, and a document nobody classified must be reported rather
than silently ignored.

The one thing it cannot be asked to do is recognise prose. It attributes a number
only when the unit and the subject are both unambiguous — see
`tools/_verify_doc_numbers.py` for why a noisier version would be turned off
within a week and protect nothing.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

pytest.importorskip("fastapi", reason="the artefact source imports the package")


def _load(name: str, filename: str):
    """Load a `tools/` script by path, the convention the citation test uses.

    Registered in ``sys.modules`` before execution: `dataclasses` resolves a
    class's module through that dict, so a module executed without it raises
    ``AttributeError: 'NoneType' object has no attribute '__dict__'`` on the first
    `@dataclass` — measured, not guessed `[M]`.
    """
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


@pytest.fixture(scope="module")
def gate():
    return _load("_doc_numbers_gate", "_verify_doc_numbers.py")


class TestItFindsWhatItClaims:
    def test_the_tests_collected_pattern_matches_how_the_pin_is_written(self, gate):
        line = "pytest tests               # 2257 tests collected (count it yourself: ...)"
        matched = [m.group(1) for p in gate.SOURCES[0].patterns for m in re.finditer(p, line)]
        assert "2257" in matched, matched

    def test_the_tests_collected_pattern_matches_the_user_guide_form(self, gate):
        line = "| `pytest tests -q` | the Python suite (2257 tests collected) |"
        matched = [m.group(1) for p in gate.SOURCES[0].patterns for m in re.finditer(p, line)]
        assert "2257" in matched, matched

    def test_it_reads_the_pin_out_of_the_readme(self, gate):
        pin = gate._pin()
        assert isinstance(pin, int) and pin > 1000, pin

    def test_the_declared_artefact_source_has_a_real_value(self, gate):
        """A source whose value is `None` would make every claim pass."""
        assert gate._value("artefacts-declared") == 12

    def test_a_quantity_in_a_living_document_is_attributed(self, gate):
        attributed, _unsourced, _exempt, _dated = gate._scan()
        live = [f for f in attributed if not f.is_source_line]
        assert live, "no live quantity was attributed at all — the gate is idle"
        assert all(f.actual is not None for f in live), live


class TestItFailsOnDisagreement:
    def test_a_mismatch_is_visible_in_the_finding(self, gate):
        """The comparison itself, with no file system involved."""
        bad = gate.Finding(
            source="tests-collected", path="docs/X.md", line=1,
            claimed=2040, actual=2257, is_source_line=False,
        )
        assert bad.ok is False
        good = gate.Finding(
            source="tests-collected", path="docs/X.md", line=1,
            claimed=2257, actual=2257, is_source_line=False,
        )
        assert good.ok is True

    def test_the_source_declaration_does_not_compare_against_itself(self, gate):
        """The pin *is* the source; reporting it as a mismatch would be circular."""
        line = gate.Finding(
            source="tests-collected", path="README.md", line=563,
            claimed=1, actual=2257, is_source_line=True,
        )
        assert line.ok is True

    def test_the_gate_returns_non_zero_on_a_mismatch(self, gate, monkeypatch, capsys):
        """End to end: a wrong number in a living document fails the run."""
        attributed, unsourced, exempted, dated = gate._scan()
        broken = [
            gate.Finding(source="tests-collected", path="docs/USER_GUIDE.md", line=189,
                         claimed=2040, actual=2257, is_source_line=False),
            *[f for f in attributed if f.is_source_line],
        ]
        monkeypatch.setattr(gate, "_scan", lambda: (broken, unsourced, exempted, dated))
        # The value read for the report must be the real one, not the claim.
        monkeypatch.setattr(gate, "_value", lambda key: 2257 if key == "tests-collected" else None)
        assert gate.main([]) == 1
        assert "MISMATCH" in capsys.readouterr().err


class TestTheSetsAreComplete:
    def test_every_document_in_docs_is_classified_by_both_gates(self):
        """A new document must be a decision in both, or in neither by omission.

        The two gates answer different questions, so their sets may differ — but a
        document classified in **neither** is a document nothing checks, and that
        has to be visible rather than inferred.
        """
        citations = _load("_doc_citations_for_numbers", "_verify_doc_citations.py")
        numbers = _load("_doc_numbers_for_citations", "_verify_doc_numbers.py")

        def classified(module) -> set[str]:
            return set(module.POINT_IN_TIME_DOCS)

        only_citations = classified(citations) - classified(numbers)
        only_numbers = classified(numbers) - classified(citations)
        assert not only_citations, (
            f"exempt in the citation gate but not in the number gate: {sorted(only_citations)}"
        )
        assert not only_numbers, (
            f"exempt in the number gate but not in the citation gate: {sorted(only_numbers)}"
        )

    def test_a_live_document_is_not_also_exempt(self, gate):
        overlap = set(gate.LIVE_DOCS) & {f"docs/{name}" for name in gate.POINT_IN_TIME_DOCS}
        assert overlap == set(), overlap


class TestItRunsOnThisTree:
    def test_the_gate_passes_here(self):
        """Wired and green, not merely written: the pin must match the tree."""
        done = subprocess.run(
            [sys.executable, str(REPO / "tools" / "_verify_doc_numbers.py")],
            cwd=str(REPO), capture_output=True, text=True, timeout=300,
        )
        assert done.returncode == 0, f"{done.stdout}\n{done.stderr}"
        assert "[doc-numbers] PASS" in done.stdout, done.stdout
        assert "[UNSOURCED]" in done.stdout or "0 [UNSOURCED]" in done.stdout


class TestTheDatedReleaseNotes:
    """RELEASE-4: the hole RELEASE-3 measured, closed by classification.

    Nine notes are dated — read, counted, never compared, because a `164 tests` in
    the 0.1.0 note is not a claim about today. The tenth is the note for the
    version being shipped, and it is compared exactly as a live document is. That
    is the line that was `2341` while the tree collected `2365`.
    """

    def test_every_release_note_on_disk_is_declared(self, gate):
        """A new note has to be a decision, not an omission."""
        on_disk = {p.name for p in REPO.glob("RELEASE_NOTES_*.md")}
        assert on_disk == set(gate.DATED_DOCS), (
            f"undeclared: {sorted(on_disk - set(gate.DATED_DOCS))}; "
            f"declared but absent: {sorted(set(gate.DATED_DOCS) - on_disk)}"
        )

    def test_the_note_for_the_current_version_is_not_dated(self, gate):
        current = f"RELEASE_NOTES_{gate._current_version()}.md"
        assert current in gate.DATED_DOCS, (
            f"{current} does not exist — the release note for the shipped version is "
            f"the one document that must"
        )
        _attributed, _unsourced, _exempt, dated = gate._scan()
        assert current not in {rel for rel, _count in dated}, (
            "the note for the version being shipped was treated as history"
        )

    def test_the_current_note_is_compared_and_an_old_one_is_not(self, gate, monkeypatch):
        """The rule, not a coincidence of what the note happens to say today.

        The 0.8.68 note deliberately does not restate the collected count — a
        release note that repeats a moving number is how `2341` survived — so
        there is nothing in it to attribute. Asserting on the *routing* instead:
        a finding in the current note reaches the comparison, the same finding in
        a past note reaches the dated tally.
        """
        current = f"RELEASE_NOTES_{gate._current_version()}.md"
        old = "RELEASE_NOTES_0.1.0.md"

        def mark(path: str) -> object:
            return gate.Finding(source="tests-collected", path=path, line=1,
                                claimed=2, actual=1, is_source_line=False)

        now, then = mark(current), mark(old)
        real_read = gate._read

        def fake_read(rel, values):
            if rel == current:
                return [now], []
            if rel == old:
                return [then], [(old, 2, "89%")]
            return real_read(rel, values)

        monkeypatch.setattr(gate, "_read", fake_read)
        attributed, _unsourced, _exempt, dated = gate._scan()
        assert now in attributed, "the note for the shipped version was not compared"
        assert then not in attributed, "a past release note was compared against today"
        assert (old, 2) in dated, dated

    def test_every_other_note_is_dated(self, gate):
        current = f"RELEASE_NOTES_{gate._current_version()}.md"
        _a, _u, _e, dated = gate._scan()
        assert {rel for rel, _count in dated} == set(gate.DATED_DOCS) - {current}, dated

    def test_a_dated_note_is_still_available_to_be_read(self, gate):
        """`_read` is what the classification leans on; it must return findings."""
        found, _unsourced = gate._read(
            "RELEASE_NOTES_0.1.0.md",
            {source.key: gate._value(source.key) for source in gate.SOURCES},
        )
        # 0.1.0 attributes no quantity with today's patterns, and that is fine —
        # what matters is that reading it is not an error and yields a list.
        assert isinstance(found, list)
