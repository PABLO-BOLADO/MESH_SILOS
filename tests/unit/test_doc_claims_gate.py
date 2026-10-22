"""The gate that reads what a document says about the repository (RELEASE-5).

Three gates already read the documentation and none of them reads a sentence about
the remote. `_verify_doc_numbers.py` compares a quantity, `_verify_doc_citations.py`
resolves an anchor, `_verify_doc_index.py` follows a link. The sentence that broke
the release — "``origin/main`` is now one commit behind it" — is none of those
three things, and it was false within a day of being written, without anybody
editing it.

The tests below are the proof the gate is not decoration. The published number
today is **0 claims checked**: RELEASE-5 fixed the seven that existed, so the live
set is clean. A gate reporting zero findings is indistinguishable from a gate that
finds nothing, which is why every extraction and comparison path is pinned here
against synthetic documents rather than against the tree, and why one test asserts
the wrapped-sentence case that a line-based grep misses.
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


@pytest.fixture(scope="module")
def gate():
    return _load("_doc_claims_gate", "_verify_doc_claims.py")


def _write(tmp_path: Path, text: str, name: str = "doc.md") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


class TestItFindsWhatItClaims:
    def test_a_plain_state_claim_is_extracted(self, gate, tmp_path):
        path = _write(tmp_path, "The tag is local and `origin/main` is behind it.\n")
        claims = gate._claims_in(path, "doc.md")
        assert len(claims) == 1, claims
        assert claims[0].relation == "behind"

    def test_the_declared_distance_is_read_as_a_number(self, gate, tmp_path):
        path = _write(tmp_path, "`origin/main` is three commits behind `HEAD`.\n")
        claim = gate._claims_in(path, "doc.md")[0]
        assert claim.declared == 3

    def test_a_wrapped_sentence_is_one_claim_not_two(self, gate, tmp_path):
        """The defect this gate was written for was split across a line break.

        `Select-String "one commit behind"` does not match a sentence wrapped
        between "one" and "commit" — measured on the real acta during RELEASE-5.
        A line-based gate would have reported zero findings on a document that
        says the wrong thing.
        """
        text = "The tag is local, and `origin/main` is now one\ncommit behind it.\n"
        path = _write(tmp_path, text)
        claims = gate._claims_in(path, "doc.md")
        assert len(claims) == 1, claims
        assert claims[0].declared == 1

    def test_a_command_in_a_fence_is_not_a_claim(self, gate, tmp_path):
        """`git rev-list --count origin/main..HEAD` is the fix, not the defect."""
        text = "Measure:\n\n```\ngit rev-list --count origin/main..HEAD   # behind\n```\n"
        path = _write(tmp_path, text)
        assert gate._claims_in(path, "doc.md") == []

    def test_a_bare_mention_without_a_relation_is_not_a_claim(self, gate, tmp_path):
        path = _write(tmp_path, "Push with `git push origin/main` when ready.\n")
        assert gate._claims_in(path, "doc.md") == []


class TestItFailsOnDisagreement:
    def test_two_behind_when_git_says_level_is_a_disagreement(self, gate):
        claim = gate.Claim("doc.md", 1, "", "behind", 2)
        assert gate._verdict(claim, ahead=0, behind=0) == "says 2 behind, git says 0"

    def test_behind_without_a_number_fails_when_level(self, gate):
        claim = gate.Claim("doc.md", 1, "", "behind", None)
        assert gate._verdict(claim, ahead=0, behind=0) == "says behind, git says level"

    def test_level_without_commits_in_between_agrees(self, gate):
        claim = gate.Claim("doc.md", 1, "", "level", None)
        assert gate._verdict(claim, ahead=0, behind=0) is None

    def test_a_stale_sentence_makes_the_gate_exit_non_zero(self, gate, tmp_path, monkeypatch, capsys):
        """One live document, one wrong sentence, exit 1 — end to end."""
        stale = _write(
            tmp_path,
            "TEMP `origin/main` is two commits behind `HEAD`, so a clone is stale.\n",
            name="LOOSE_ENDS.md",
        )
        monkeypatch.setattr(gate, "LIVE_DOCS", ("LOOSE_ENDS.md",))
        monkeypatch.setattr(gate, "DATED_DOCS", {})
        monkeypatch.setattr(gate, "REPO", tmp_path)
        monkeypatch.setattr(gate, "_scanned", lambda: [stale])
        monkeypatch.setattr(gate, "_current_version", lambda: None)
        monkeypatch.setattr(gate, "_state", lambda: (0, 0))

        assert gate.main([]) == 1
        err = capsys.readouterr().err
        assert "MISMATCH" in err
        assert "says 2 behind, git says 0" in err


class TestDatedDocumentsAreExemptWithAReason:
    def test_a_dated_document_is_exempt_not_failed(self, gate, tmp_path, monkeypatch, capsys):
        """An acta may say what was true on its own day; re-measuring it is wrong."""
        dated = _write(
            tmp_path,
            "`origin/main` is now one commit behind it, as measured that day.\n",
            name="CLOSURE_BACK.md",
        )
        monkeypatch.setattr(gate, "LIVE_DOCS", ())
        monkeypatch.setattr(gate, "DATED_DOCS", {"CLOSURE_BACK.md": "this band's own report"})
        monkeypatch.setattr(gate, "REPO", tmp_path)
        monkeypatch.setattr(gate, "_scanned", lambda: [dated])
        monkeypatch.setattr(gate, "_current_version", lambda: None)
        monkeypatch.setattr(gate, "_state", lambda: (0, 0))

        assert gate.main([]) == 0
        out = capsys.readouterr().out
        assert "1 in dated document(s) exempt with a reason" in out
        assert "0 state claim(s) checked" in out

    def test_every_exemption_carries_a_reason(self, gate):
        assert all(reason.strip() for reason in gate.DATED_DOCS.values())

    def test_a_live_document_is_not_also_exempt(self, gate):
        assert not (set(gate.LIVE_DOCS) & set(gate.DATED_DOCS))


class TestTheScopeIsWhatItSays:
    def test_every_document_under_docs_is_classified_by_this_gate(self, gate):
        """A new document must be a decision here, not an unread file."""
        classified = set(gate.LIVE_DOCS) | {
            f"docs/{name}" for name in gate.DATED_DOCS if not name.startswith("RELEASE_NOTES_")
        }
        on_disk = {f"docs/{p.name}" for p in (REPO / "docs").glob("*.md")}
        assert on_disk - classified == set(), sorted(on_disk - classified)

    def test_every_release_note_on_disk_is_declared(self, gate):
        on_disk = {p.name for p in REPO.glob("RELEASE_NOTES_*.md")}
        assert on_disk - set(gate.DATED_DOCS) == set()

    def test_loose_ends_is_live_here_and_dated_in_the_numbers_gate(self, gate):
        """The one deliberate divergence, asserted so it stays deliberate."""
        numbers = _load("_doc_numbers_gate_for_scope", "_verify_doc_numbers.py")
        assert "docs/LOOSE_ENDS.md" in gate.LIVE_DOCS
        assert "LOOSE_ENDS.md" in numbers.POINT_IN_TIME_DOCS

    def test_the_note_for_the_current_version_is_live(self, gate):
        current = gate._current_version()
        assert current, "the package version must be readable"
        assert gate._is_live(f"RELEASE_NOTES_{current}.md", current)
        assert not gate._is_live("RELEASE_NOTES_0.8.45.md", current)


class TestItRunsOnThisTree:
    def test_the_gate_exits_zero_here(self, gate):
        assert gate.main([]) == 0

    def test_it_reports_zero_disagreements(self, gate, capsys):
        assert gate.main([]) == 0
        out = capsys.readouterr().out
        assert "0 disagree" in out
        assert "checked against git" in out
