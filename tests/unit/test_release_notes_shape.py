"""The shape of a release note, held by a test rather than by habit (RELEASE-4).

Ten notes, and before this goal they had six shapes between them. The most recent
one — the note a reader opens first — was the least uniform: no thesis in the
title, no `Released:` line, nothing to say which version or which licence the
reader was looking at. Every note was *reachable* and every link in them
*resolved*: the index gate was green, the citation gate was green, the number
gate never opened them. Uniformity is nobody's gate, so it decayed quietly.

This module is that gate, and it is deliberately narrow. It checks the three
things a reader needs before the prose starts:

* the title names the version, in the form ``# MESH_SILOS <version> — <thesis>``,
  and the version in the title is the version in the file name;
* the second non-empty line is ``Released: <date> · EUPL-1.2 · <url>``, with the
  URL as an **autolink** so it renders as a link on every renderer;
* no note carries a bare ``https://github.com/PABLO-BOLADO`` URL, which markdownlint
  flags and which silently fails to link on the platforms that matter.

**It does not check the prose**, and in particular it does not check that a thesis
is a good thesis — that is a judgement, and a test that pretends to make it would
be a test that can be satisfied by a lie. What it does check is that the thesis is
*derived*: it refuses to pass a title that is the version and nothing else, and
refuses a title that names a different version than its own file.

The width of a `Released:` date is also not invented here. The date was taken from
the tree — the release commit for 0.8.64/65/66/68, the first commit that names the
version for 0.1.0/0.2.0 — and a note with no evidence for a date is listed in
:data:`NO_DATE_EVIDENCE` with the reason, because a fabricated date in a release
document is worse than a missing one.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
NOTES = sorted(REPO.glob("RELEASE_NOTES_*.md"))

#: Note -> why it has no `Released:` line. Empty, and that is the finding: every
#: one of the ten has a date that came from git. Kept as a mapping rather than
#: deleted so that the *next* note without evidence has somewhere to be honest.
NO_DATE_EVIDENCE: dict[str, str] = {}

#: Note -> why the title carries no thesis after the version. Empty: all ten do.
NO_THESIS: dict[str, str] = {}

_RELEASED = re.compile(
    r"^Released: (\d{4}-\d{2}-\d{2}) · EUPL-1\.2 · <(https://\S+)>$"
)
_TITLE = re.compile(r"^# MESH_SILOS (\d+\.\d+\.\d+)(?: — (.+))?$")


def _version_from_name(path: Path) -> str:
    match = re.fullmatch(r"RELEASE_NOTES_(.+)\.md", path.name)
    assert match, f"{path.name} is not a release note name"
    return match.group(1)


def _non_empty_lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _notes() -> list[Path]:
    assert NOTES, "no RELEASE_NOTES_*.md found — the test would pass vacuously"
    return NOTES


class TestTheSetIsWhatWeThinkItIs:
    def test_there_are_ten_notes(self):
        assert len(_notes()) == 10, [p.name for p in _notes()]

    def test_every_note_is_named_for_its_version(self):
        for path in _notes():
            assert re.fullmatch(r"\d+\.\d+\.\d+", _version_from_name(path)), path.name

    def test_the_exception_lists_name_real_notes(self):
        """An exception for a file that does not exist hides the next real one."""
        names = {p.name for p in _notes()}
        for declared in (*NO_DATE_EVIDENCE, *NO_THESIS):
            assert declared in names, declared


class TestTheTitleCarriesTheThesis:
    def test_the_first_line_is_the_title_form(self):
        for path in _notes():
            first = _non_empty_lines(path)[0]
            assert _TITLE.match(first), f"{path.name}: {first!r}"

    def test_the_title_names_its_own_version(self):
        """The failure this catches: a note renamed and a title left behind."""
        for path in _notes():
            match = _TITLE.match(_non_empty_lines(path)[0])
            assert match, path.name
            assert match.group(1) == _version_from_name(path), (
                f"{path.name} is titled {match.group(1)}"
            )

    def test_the_title_says_what_changed(self):
        for path in _notes():
            if path.name in NO_THESIS:
                assert NO_THESIS[path.name].strip(), path.name
                continue
            match = _TITLE.match(_non_empty_lines(path)[0])
            assert match, path.name
            thesis = (match.group(2) or "").strip()
            assert thesis, (
                f"{path.name} is titled with a version and nothing else — a reader "
                f"learns nothing from it and it is the first thing they see"
            )
            # No length threshold. One was written first — `len(thesis) >= 20` — and
            # it failed `first public alpha`, which is a thesis of 18 characters and
            # a perfectly good one. A gate that measures the *size* of a phrase is
            # measuring its own convenience, not the document.
            assert re.search(r"[a-z]", thesis), f"{path.name}: {thesis!r} has no words"


class TestTheReleasedLineIsUniform:
    def test_the_second_line_is_the_released_line(self):
        for path in _notes():
            if path.name in NO_DATE_EVIDENCE:
                assert NO_DATE_EVIDENCE[path.name].strip(), path.name
                continue
            second = _non_empty_lines(path)[1]
            assert _RELEASED.match(second), f"{path.name}: {second!r}"

    def test_the_date_is_a_real_date(self):
        from datetime import date

        for path in _notes():
            if path.name in NO_DATE_EVIDENCE:
                continue
            match = _RELEASED.match(_non_empty_lines(path)[1])
            assert match, path.name
            year, month, day = (int(part) for part in match.group(1).split("-"))
            assert date(year, month, day), path.name

    def test_the_licence_and_the_url_are_on_every_one(self):
        for path in _notes():
            if path.name in NO_DATE_EVIDENCE:
                continue
            match = _RELEASED.match(_non_empty_lines(path)[1])
            assert match, path.name
            assert match.group(2) == "https://github.com/PABLO-BOLADO/MESH_SILOS", path.name


class TestNoBareUrls:
    def test_no_note_carries_a_bare_repository_url(self):
        """markdownlint's MD034; it bit 0.4.0 and 0.5.0 and left them behind."""
        for path in _notes():
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"(?<![<(])https://github\.com/PABLO-BOLADO\S*", text):
                line_no = text.count("\n", 0, match.start()) + 1
                pytest.fail(f"{path.name}:{line_no} bare URL {match.group(0)!r}")

    def test_the_released_line_autolinks_rather_than_bare_links(self):
        for path in _notes():
            if path.name in NO_DATE_EVIDENCE:
                continue
            line = _non_empty_lines(path)[1]
            assert "<https://" in line and line.count("https://") == 1, path.name
