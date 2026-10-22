#!/usr/bin/env python3
"""A document may state the rule, or it may state the state. Only one survives.

Four gates read this documentation and the first three each answer one question:
``_verify_doc_citations.py`` resolves a ``file:line`` anchor,
``_verify_doc_numbers.py`` compares a quantity to a source, and
``_verify_doc_index.py`` follows a link. **None of them reads a sentence about the
state of the repository itself**, and that is the sentence that broke the release.

RELEASE-4 ended by writing, in three documents, that ``origin/main`` was one
commit behind the tag, that a clone today got a particular commit, and that
publishing took two commands. Every one of those was true when it was measured and
false within a day — because somebody pushed. Nothing was edited to make them
wrong: **a claim about a remote decays the moment the remote moves**, and no gate
in the repository was watching the remote.

## What this gate reads

A **state claim** is a sentence, in prose, that names ``origin/main`` and asserts a
relation to it — *behind*, *ahead*, *level*, *in sync*, *up to date*. The relation
is what makes the sentence checkable: "``origin/main``" alone is a command or a
noun, and "behind" alone could be about anything.

Two deliberate narrowings, both of them measured rather than assumed:

* **Fenced code blocks are prose-free.** ``git rev-list --count origin/main..HEAD``
  is a *command*, and it is the thing this gate wants a document to carry in place
  of a claim. Reading commands as claims would penalise the fix.
* **Only a relation to the remote is claimed.** A bare short SHA is not a claim:
  an audit that cites ``d959a81`` is saying "this is the commit I audited", which
  is dated information and is checked by nothing-or-nobody on purpose. Requiring a
  relation word next to it would need the gate to know *which* relation a
  paragraph meant, and a gate that guesses is the gate this one replaces.

## The two answers

For each claim the gate computes what ``git`` says now and compares:

===============  =========================================  ==========================
relation         holds when                                 number, if declared
===============  =========================================  ==========================
``behind``       ``git rev-list --count HEAD..origin/main`` ``> 0``  equals it
``ahead``        ``git rev-list --count origin/main..HEAD`` ``> 0``  equals it
``level``        both counts are ``0``                     — (must be absent)
===============  =========================================  ==========================

## Scope, and one deliberate divergence

``docs/LOOSE_ENDS.md`` is classified *point in time* by
``tools/_verify_doc_numbers.py``, for a good reason: its quantities are captured
as found. It is **live for this gate**. A running list of what is still open is a
description of today by definition, and "what is still open" that describes a
closed reality is precisely the defect this gate exists for — it is where two of
the seven stale sentences lived. The two gates answer different questions about the
same file, which is the same argument the other gates already make for their own
list divergence.

The second divergence is the opposite direction and is copied rather than
invented: the release note whose version equals ``mesh_silos.__version__`` is
**live**, for the same reason ``tools/_verify_doc_numbers.py`` compares its
quantities. It describes the tree being shipped. That is the document a reader
opens first, and it is where the third stale sentence lived.

Run from the repository root::

    python tools/_verify_doc_claims.py            # check
    python tools/_verify_doc_claims.py --list     # every claim, its fate, and why

Exit codes: ``0`` pass, ``1`` a claim disagrees with git, ``3`` skip (no
``origin/main`` to compare against — a checkout with no remote cannot lie about one).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DOCS = REPO / "docs"

#: Documents whose state claims are about **today**, and are therefore checked.
#: The living set (the eight ``tools/_verify_doc_citations.py`` protects, ``README.md``
#: included), plus ``docs/LOOSE_ENDS.md`` — see the module docstring for why that
#: last one diverges from the numbers gate. ``docs/UI_DESIGN.md`` is in the citation
#: gate's living set and is included here even though
#: ``tools/_verify_doc_numbers.py`` leaves it out: it carries no attributable
#: quantities, but a sentence in it about the remote would still be about today,
#: and the scope of this gate is claims, not numbers.
LIVE_DOCS: tuple[str, ...] = (
    "README.md",
    "docs/ARCHITECTURE.md",
    "docs/BACKEND_AUDIT.md",
    "docs/ENGINE.md",
    "docs/LOOSE_ENDS.md",
    "docs/PERFORMANCE.md",
    "docs/RELEASED.md",
    "docs/RUNBOOK.md",
    "docs/SECURITY.md",
    "docs/UI_DESIGN.md",
    "docs/USER_GUIDE.md",
)

#: Everything else that is scanned, with the reason its state claims are exempt.
#: A dated document says what was true when it was written, and re-measuring it
#: would be wrong rather than merely expensive — the same argument
#: ``tools/_verify_doc_numbers.py`` makes for quantities.
DATED_DOCS: dict[str, str] = {
    "ANTI_SLOP.md": "worked examples of past defects",
    "APPLIANCE_AUDIT.md": "audit of a past revision",
    "AUDIT.md": "point-in-time defect register",
    "CLOSURE_BACK.md": "this band's own report; each goal describes its own day",
    "CLOSURE_FRONT.md": "the front band's own report; not this band's document",
    "CONVERSATION_LOG.md": "verbatim log; statements are quotes",
    "DESIGN.md": "front band's design note; not this band's document",
    "FAQ.md": "front band's document; not this band's document",
    "FINE_TUNE.md": "training guide, not a description of the tree",
    "GOAL_PROMPT_FINAL.md": "a prompt, not a description of the tree",
    "IMPROVEMENT_PLAN.md": "plan measured against a past revision",
    "ITINERARY.md": "a work itinerary, not a description of the tree",
    "MASTER_PROMPT.md": "a prompt, not a description of the tree",
    "MASTER_PROMPT_PRODUCTION.md": "a prompt, not a description of the tree",
    "PRODUCT_AUDIT.md": "scored audit of a past revision",
    "ROADMAP.md": "historical roadmap; proposals and past measurements",
    "UI_UX_AUDIT.md": "front band's audit; not this band's document",
    "UPGRADE_AUDIT.md": "debt audit of a past revision",
    "VERIFICATION_PLAN.md": "verification plan of a past revision",
    "RELEASE_NOTES_0.1.0.md": "describes 0.1.0",
    "RELEASE_NOTES_0.2.0.md": "describes 0.2.0",
    "RELEASE_NOTES_0.3.0.md": "describes 0.3.0",
    "RELEASE_NOTES_0.4.0.md": "describes 0.4.0",
    "RELEASE_NOTES_0.5.0.md": "describes 0.5.0",
    "RELEASE_NOTES_0.8.45.md": "describes 0.8.45",
    "RELEASE_NOTES_0.8.64.md": "describes 0.8.64",
    "RELEASE_NOTES_0.8.65.md": "describes 0.8.65",
    "RELEASE_NOTES_0.8.66.md": "describes 0.8.66",
    "RELEASE_NOTES_0.8.68.md": "describes 0.8.68",
}

#: ``origin/main`` — the remote-tracking ref these documents name. ``origin main``
#: (a space) is a push command and is deliberately not matched.
_REMOTE = re.compile(r"\borigin/main\b")

#: The relation words that turn a mention into a claim.
_RELATION = re.compile(
    r"\b(behind|ahead|level|diverged)\b|\bin sync\b|\bup[ -]to[ -]date\b",
    re.IGNORECASE,
)

#: ``one commit behind`` / ``3 commits ahead`` — an optional declared distance.
_DISTANCE = re.compile(
    r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+commits?\b",
    re.IGNORECASE,
)

_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True)
class Claim:
    """One sentence that asserts a relation to ``origin/main``."""

    document: str
    line: int
    sentence: str
    relation: str
    declared: int | None

    @property
    def where(self) -> str:
        return f"{self.document}:{self.line}"


def _git(*args: str) -> str | None:
    """Run a git command, returning its stdout, or ``None`` if it fails."""
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - environment
        return None
    if done.returncode != 0:
        return None
    return done.stdout


def _scanned() -> list[Path]:
    """Every markdown document this gate is responsible for."""
    found: list[Path] = []
    for name in LIVE_DOCS:
        path = REPO / name
        if path.is_file():
            found.append(path)
    for name in DATED_DOCS:
        path = (DOCS / name) if not name.startswith("RELEASE_NOTES_") else (REPO / name)
        if path.is_file():
            found.append(path)
    return found


def _current_version() -> str | None:
    """``mesh_silos.__version__``, or ``None`` if the package cannot be imported.

    Read through the package rather than a file name so that there is one notion of
    "the current version" in the repository — the one ``_verify_publication.py``
    holds ``pyproject.toml`` and ``CITATION.cff`` to.
    """
    sys.path.insert(0, str(REPO))
    try:
        from mesh_silos import __version__
    except Exception:  # pragma: no cover - defensive, mirrors the numbers gate
        return None
    return __version__


def _is_live(rel: str, current: str | None) -> bool:
    """Whether a document's state claims are about today."""
    if rel in LIVE_DOCS:
        return True
    match = re.fullmatch(r"RELEASE_NOTES_(.+)\.md", rel)
    return bool(match and current and match.group(1) == current)


def _prose_blocks(path: Path) -> list[tuple[int, str]]:
    """``(first line number, text)`` for each block of prose outside code fences.

    Blocks, not lines: a sentence in these documents is wrapped at 80 columns, so
    a line-based scan sees "one" and "commit behind" in different records. That is
    not a hypothetical — the sentence this gate was written for split exactly there.
    """
    blocks: list[tuple[int, str]] = []
    current: list[str] = []
    start = 0
    in_fence = False
    for number, raw in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        if _FENCE.match(raw):
            in_fence = not in_fence
            if current:
                blocks.append((start, " ".join(current)))
                current = []
            continue
        if in_fence:
            continue
        if not raw.strip():
            if current:
                blocks.append((start, " ".join(current)))
                current = []
            continue
        if not current:
            start = number
        current.append(raw.strip())
    if current:
        blocks.append((start, " ".join(current)))
    return blocks


def _sentences(block: str) -> list[str]:
    """Split a block into sentences, keeping the terminator."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z`*(\[])", block)
    return [part.strip() for part in parts if part.strip()]


def _claims_in(path: Path, rel: str) -> list[Claim]:
    """Every state claim in one document."""
    claims: list[Claim] = []
    for line, block in _prose_blocks(path):
        for sentence in _sentences(block):
            if not _REMOTE.search(sentence):
                continue
            relation_match = _RELATION.search(sentence)
            if not relation_match:
                continue
            relation = relation_match.group(0).lower()
            if relation.startswith("up"):
                relation = "level"
            if relation == "in sync":
                relation = "level"
            distance = _DISTANCE.search(sentence)
            declared = None
            if distance:
                token = distance.group(1).lower()
                declared = _WORDS.get(token) if token in _WORDS else int(token)
            claims.append(Claim(rel, line, sentence, relation, declared))
    return claims


def _state() -> tuple[int, int] | None:
    """``(ahead, behind)`` of ``HEAD`` against ``origin/main``, or ``None``."""
    behind_raw = _git("rev-list", "--count", "HEAD..origin/main")
    ahead_raw = _git("rev-list", "--count", "origin/main..HEAD")
    if behind_raw is None or ahead_raw is None:
        return None
    try:
        return int(ahead_raw.strip()), int(behind_raw.strip())
    except ValueError:  # pragma: no cover - git printed something unexpected
        return None


def _verdict(claim: Claim, ahead: int, behind: int) -> str | None:
    """``None`` when the claim agrees with git, else the disagreement."""
    if claim.relation == "behind":
        if claim.declared is not None:
            if behind != claim.declared:
                return f"says {claim.declared} behind, git says {behind}"
        elif behind == 0:
            return "says behind, git says level"
    elif claim.relation == "ahead":
        if claim.declared is not None:
            if ahead != claim.declared:
                return f"says {claim.declared} ahead, git says {ahead}"
        elif ahead == 0:
            return "says ahead, git says level"
    elif claim.relation in {"level", "diverged"}:
        if claim.declared is not None:
            return "states a distance while claiming a state"
        if claim.relation == "level" and (ahead or behind):
            return f"says level, git says {ahead} ahead / {behind} behind"
        if claim.relation == "diverged" and not (ahead and behind):
            return f"says diverged, git says {ahead} ahead / {behind} behind"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true", help="every claim and its fate")
    args = parser.parse_args(argv)

    state = _state()
    if state is None:
        print(
            "[doc-claims] SKIP: no `origin/main` to compare against (a checkout with no remote cannot lie about one)",
            file=sys.stderr,
        )
        return 3
    ahead, behind = state

    documents = _scanned()
    if not documents:  # pragma: no cover - a broken checkout, not a verdict
        print("[doc-claims] FAIL: no document found to scan", file=sys.stderr)
        return 1

    current = _current_version()
    checked: list[tuple[Claim, str | None]] = []
    exempt: list[tuple[Claim, str]] = []
    for path in documents:
        rel = path.relative_to(REPO).as_posix()
        for claim in _claims_in(path, rel):
            if _is_live(rel, current):
                checked.append((claim, _verdict(claim, ahead, behind)))
            else:
                reason = DATED_DOCS.get(path.name) or DATED_DOCS.get(rel) or "dated"
                exempt.append((claim, reason))

    disagreeing = [(claim, why) for claim, why in checked if why]

    if args.list:
        for claim, why in checked:
            mark = "FAIL" if why else "OK  "
            distance = "" if claim.declared is None else f" [{claim.declared}]"
            print(f"[doc-claims] {mark} {claim.where} {claim.relation}{distance}")
            if why:
                print(f"[doc-claims]      {why}")
        for claim, reason in exempt:
            print(f"[doc-claims] EXEMPT {claim.where} {claim.relation} ({reason})")

    for claim, why in disagreeing:
        print(f"[doc-claims] MISMATCH {claim.where} {claim.relation}: {why}", file=sys.stderr)

    if disagreeing:
        print(
            f"[doc-claims] FAIL: {len(disagreeing)} of {len(checked)} state claim(s) "
            f"disagree with git (ahead={ahead}, behind={behind})",
            file=sys.stderr,
        )
        return 1

    print(
        f"[doc-claims] PASS: {len(checked)} state claim(s) checked against git, "
        f"0 disagree; {len(exempt)} in dated document(s) exempt with a reason "
        f"(ahead={ahead}, behind={behind})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
