#!/usr/bin/env python3
"""Every quantity in a *living* document must match a declared source (B12).

## The hole this closes, and the hole it does not

`tools/_verify_doc_citations.py` checks `file:line` anchors. It cannot check a
number, and this session produced four numbers that were true when written and
false when read:

===================================  ====================================
what the document said               what the tree said
===================================  ====================================
`2040 collected` in the acta         2241, then 2257
`NOT TOUCHED` cited five files       four of them had been deleted
the sweep's comment                  denied the connector registered under it
`/api/artifacts 0.1 KB`              false after the change that produced it
===================================  ====================================

So this tool extracts quantities with an unambiguous unit from the living
documents and compares each one against a source it names and can execute.

**What it is honest about not doing.** It does *not* catch the `2040` case as
that case actually happened. That number lived in `CLOSURE_BACK.md`, a goal acta,
and an acta describes the tree of the day it was written — re-requiring it to
match today would either freeze the document or make every acta wrong a week
later. Actas are exempt, with the reason stated, exactly as the citation gate
exempts them. The class this gate *does* protect is the one a user acts on: a
number in `README.md` or `USER_GUIDE.md` that a reader will believe about the
version they are holding.

## No false positives, because a noisy gate is a disabled gate

A gate that goes red on legitimate prose is turned off within a week, and then it
protects nothing. So:

* a quantity is only **attributed** when its unit and its subject are both
  unambiguous — `N tests collected`, `the declared artefact set (N entries)`;
* anything else that *looks* like a quantity is reported as ``[UNSOURCED]`` with
  its file and line, and **does not fail the run**;
* the summary always prints the count of each, so the reader can see how much of
  the document set is actually covered instead of assuming all of it is.

## Two gaps this gate knows about, and why neither is closed by a pattern

Both were found by a wrong number surviving a green run. Recorded here rather
than half-fixed, because the fix each one invites is a false positive.

**Gap 1 — the bare `N collected` form.** ``RELEASE_NOTES_0.8.68.md`` line 156
said `` `2341 collected` `` while the tree collected 2365, and this gate passed.
The attributed pattern is ``(\\d[\\d,]*)\\s+tests?\\s+collected``, which requires
the word *tests* between the number and the verb, and the file did not have it.

Adding `` `?(\\d[\\d,]*)\\s+collected`? `` was **measured, not assumed**
(2026-10-21): across all eight `LIVE_DOCS` it newly attributes exactly **one**
line, ``docs/BACKEND_AUDIT.md:75``, and that line is a *history* — "stated 2294
collected tests; the tree collected 2318 … 2341 … 2348 … 2365". It would compare
2294 against 2365 and fail. One new attribution, and it is wrong. Not added.

The narrow fix that would be safe: attribute only when the number is followed by
`collected` **and the line contains no other number followed by a historical
verb** — which is a heuristic with no clean boundary, so it is not proposed. The
honest position is that a document should say `N tests collected`, which is what
the strict pattern rewards, and that the release-note form is a hole.

**Gap 2, and it is the larger one — release notes are not scanned at all.**
``_scan`` iterates :data:`LIVE_DOCS`, which is eight files under the root and
`docs/`, and **never opens a root `.md` other than `README.md`**. So even a
perfect pattern would not have seen line 156, because the file is outside the
scan set entirely — it is not `[UNSOURCED]`, not exempt, simply not read. That is
the same shape as RELEASE-1's finding that a citation gate cannot see a document
that does not exist: coverage that reads as complete because the gap has no
address.

Closing Gap 2 means deciding whether the `RELEASE_NOTES_*.md` files are living
 documents or historical records. They are neither: they describe one version and
 are never revised, which makes their numbers *dated* rather than *stale* — the
 argument `POINT_IN_TIME_DOCS` already makes for actas. So they are a fourth
 classification, :data:`DATED_DOCS`, and the decision was **measured before it was
 taken** (RELEASE-4, 2026-10-21).

With the ten notes inside the scan set, **nine** of them are dated (22 quantities
counted, not compared) and the tenth — the note for the version being shipped
right now — is compared exactly as a live document is. Measured on the tree as it
stood, that change attributes **one** quantity and fails **none**:

================================================  ========================
reading of the ten notes                          value
================================================  ========================
quantities that would be compared                 **1** (`0.8.68`: 2365 against
                                                   a pin of 2365)
quantities that would FAIL                       **0**
misleading-but-harmless lines, if the notes were   **23** (`89%`, `6 silos`,
listed as `[UNSOURCED]` like live documents       `430 files`, …)
================================================  ========================

The 23 are why the dated documents are **counted, not listed**. Every one of them
is true of the version that wrote it and false of today by design (`164 tests` in
`0.1.0`). Printing them would take the report from 65 `[UNSOURCED]` lines to 88,
of which the new third would be noise of exactly the kind that gets a gate switched
off — and the `0.8.68` line that started this would still be the only one that
mattered.

The rule that makes this worth doing at all: **the release note for the current
version is not dated.** It describes the tree being shipped, so it is compared.
That is precisely the line RELEASE-3 found wrong — `2341` where the tree collected
`2365` — and under this classification that line now fails the gate instead of
passing it. When `0.8.69` is cut, `0.8.68` becomes dated and stops being compared,
which is correct rather than a loophole: from then on it describes history.

Run::

    python tools/_verify_doc_numbers.py            # sources that need no test run
    python tools/_verify_doc_numbers.py --list     # every quantity found, verbatim
    python tools/_verify_doc_numbers.py --with-collect   # also verify the pin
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

#: Documents that describe the tree **as it is**. Same list as the citation gate,
#: plus `README.md`, which lives at the root and is the most-read document in the
#: repository.
LIVE_DOCS: tuple[str, ...] = (
    "README.md",
    "docs/ARCHITECTURE.md",
    "docs/BACKEND_AUDIT.md",
    "docs/ENGINE.md",
    "docs/PERFORMANCE.md",
    "docs/RELEASED.md",
    "docs/RUNBOOK.md",
    "docs/SECURITY.md",
    "docs/USER_GUIDE.md",
)

#: The same exemptions as the citation gate, for the same reason: a document
#: pinned to a past revision states what was true then. Duplicated on purpose
#: rather than imported — `tools/` has no package `__init__`, and the two lists
#: answer different questions ("may this anchor move?" vs "may this number
#: age?"), so they are allowed to diverge for a document that is one and not the
#: other. A test asserts that every document in one set is classified in both.
POINT_IN_TIME_DOCS: dict[str, str] = {
    "ANTI_SLOP.md": "worked examples of past defects; numbers are illustrative",
    "APPLIANCE_AUDIT.md": "audit of revision d959a81; numbers are true for that revision",
    "AUDIT.md": "point-in-time defect register",
    "CLOSURE_BACK.md": "this band's own report; each goal describes its own day",
    "CLOSURE_FRONT.md": "the front band's own report; not this band's document",
    "CONVERSATION_LOG.md": "verbatim log; quantities are quotes",
    "DESIGN.md": "front band's design note; not this band's document",
    "FAQ.md": "front band's document; not this band's document",
    "FINE_TUNE.md": "training guide with example sizes",
    "GOAL_PROMPT_FINAL.md": "a prompt, not a description of the tree",
    "IMPROVEMENT_PLAN.md": "plan measured against a past revision",
    "ITINERARY.md": "a work itinerary, not a description of the tree",
    "LOOSE_ENDS.md": "a running note of loose ends, captured as found",
    "MASTER_PROMPT.md": "a prompt, not a description of the tree",
    "MASTER_PROMPT_PRODUCTION.md": "a prompt, not a description of the tree",
    "PRODUCT_AUDIT.md": "scored audit of a past revision",
    "ROADMAP.md": "historical roadmap; proposals and past measurements",
    "UI_UX_AUDIT.md": "front band's audit; not this band's document",
    "UPGRADE_AUDIT.md": "debt audit of a past revision",
    "VERIFICATION_PLAN.md": "verification plan of a past revision",
}

#: The release notes: root documents that describe **one version** and are never
#: revised. Scanned, so the gap has an address; their quantities are counted and
#: **not compared**, because they were true of the version that wrote them.
#:
#: The exception is the note for the version being shipped right now — see
#: :func:`_current_version`. It is compared exactly as a live document is, because
#: the tree it describes is the tree in hand. That is the line RELEASE-3 found
#: wrong and this gate could not see, and it is why the classification is worth
#: having rather than merely tidy.
DATED_DOCS: dict[str, str] = {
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


@dataclass(frozen=True)
class Source:
    """A quantity the gate knows how to check, and where its truth comes from."""

    key: str
    #: What the number counts, in the words the report uses.
    describes: str
    #: The command that produces the value. Printed, so a reader can reproduce it.
    command: str
    #: Matched anywhere in a living document; group 1 is the number.
    patterns: tuple[str, ...]


#: The attributed quantities. Deliberately short: an entry here is a promise that
#: the gate can tell a claim from a coincidence, and a false promise is worse than
#: a missing one.
SOURCES: tuple[Source, ...] = (
    Source(
        key="tests-collected",
        describes="tests collected by `pytest tests`",
        command="pytest tests --collect-only -q   (the pin in README.md is asserted "
                "against it by tests/unit/test_readme_truth.py)",
        #: One pattern, and it requires the word `collected`. It used to have a
        #: second one, ``\((\d[\d,]*)\s+tests?\)``, for the parenthesised form —
        #: and that form is ambiguous: "`test_pairs_contract.py` (17 tests)" is a
        #: claim about that module, not about the suite. Measured on 2026-10-21,
        #: the loose pattern had never attributed anything the strict one did not
        #: already catch, and the first time a document named a module's own test
        #: count it failed the gate with `document says 17, source says 2348`.
        #: Removed: a pattern whose only effect is a false positive is not
        #: coverage, it is the noise that gets a gate switched off.
        patterns=(
            r"(\d[\d,]*)\s+tests?\s+collected",
        ),
    ),
    Source(
        key="artefacts-declared",
        describes="entries in the declared artefact set",
        command="len(mesh_silos.outputs.artefact_set.PRODUCED_BY_EVERY_PATH)",
        patterns=(
            r"declared artefact set \((\d+)\s+entries?\)",
            r"(\d+)\s+entr(?:y|ies)\s+declared",
        ),
    ),
    Source(
        key="silent-handlers",
        describes="`except` handlers walked by the AST audit",
        command="python tools/_audit_silent_failures.py --json   (the `total` field)",
        patterns=(
            r"(\d[\d,]*)\s+handlers",
        ),
    ),
    Source(
        key="coverage-floor",
        describes="the coverage floor enforced by `tools/ci.py`",
        command="the `COVERAGE_MIN` constant in tools/ci.py",
        patterns=(
            r"coverage floor of (\d+)\s*%",
        ),
    ),
    Source(
        key="ui-map-kb",
        describes="gzipped initial JavaScript for `/map`",
        command="python tools/_measure_ui_budget.py --json   "
                "(routes_gzip_kb['/map']; SKIPs to unattributed when "
                "frontend/out is not built)",
        patterns=(
            r"\|\s*`/map`\s*\|[^|]*\|\s*\*\*([\d.]+) KB\*\*",
        ),
    ),
    Source(
        key="ui-results-kb",
        describes="gzipped initial JavaScript for `/results`",
        command="python tools/_measure_ui_budget.py --json   "
                "(routes_gzip_kb['/results']) — the tightest margin in the "
                "product, 313.0 against a 320 KB ceiling",
        patterns=(
            r"\|\s*`/results`\s*\|[^|]*\|\s*\*\*([\d.]+) KB\*\*",
        ),
    ),
)

#: A quantity whose unit is unambiguous but which this gate has no source for.
#: Listed, never failed: an unattributed number is a gap in the gate, not an
#: error in the document.
_OBSERVED = (
    r"(\d[\d,]*)\s+artefacts?(?![\)\w])",
    r"(\d[\d,]*)\s+engines?",
    r"(\d[\d,]*)\s+silos?",
    r"(\d[\d,]*)\s+files?",
    r"(\d[\d,]*)\s*%",
    r"(\d[\d,.]*)\s*KB",
    r"(\d[\d,.]*)\s*MB",
)


def _number(text: str) -> int | float:
    """A claimed quantity. Floats are kept as floats: a KB figure is not one."""
    cleaned = text.replace(",", "").replace("\u00a0", "").replace(" ", "")
    return float(cleaned) if "." in cleaned else int(cleaned)


def _pin() -> int | None:
    """The pinned test count, read out of `README.md` — its own declaration.

    `README.md` is where the pin lives, and `tests/unit/test_readme_truth.py`
    asserts it against `pytest --collect-only`. So the pin is a *source*, not a
    claim: the gate reports the line that declares it separately from the lines
    that repeat it, and never compares it with itself.
    """
    path = REPO / "README.md"
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.search(r"#\s*(\d[\d,]*)\s+tests?\s+collected", line)
        if match:
            return _number(match.group(1))
    return None


def _ui_route_kb(route: str) -> float | None:
    """The gzipped initial-JS figure the UI budget tool measures for a route.

    Imported rather than copied, for the same reason the handler count is:
    a document that states a number the tool can recount must be checked
    against the tool. ``None`` when the export has not been built — the gate
    then reports the quantity as unattributed instead of failing, because a
    missing build directory is not a documentation error.
    """
    sys.path.insert(0, str(REPO / "tools"))
    import _measure_ui_budget as ui

    if not ui.EXPORT.is_dir():
        return None
    for name, html in ui._routes():
        if name.strip("/") == route:
            _raw, gzipped, _chunks = ui._chunk_bytes(html)
            return round(gzipped / 1024.0, 1)
    return None


def _value(key: str) -> int | float | None:
    if key == "tests-collected":
        return _pin()
    if key == "artefacts-declared":
        sys.path.insert(0, str(REPO))
        from mesh_silos.outputs.artefact_set import PRODUCED_BY_EVERY_PATH

        return len(PRODUCED_BY_EVERY_PATH)
    if key == "silent-handlers":
        # The tool, not a copy of its answer: a document that states a count the
        # tool can recount must be checked against the tool, or the two drift and
        # neither is evidence.
        sys.path.insert(0, str(REPO / "tools"))
        import _audit_silent_failures as audit

        return len(audit.scan())
    if key == "coverage-floor":
        # Read, not run: the whole point is that the number in the prose is the
        # number the gate enforces. A 7-minute suite cannot be a doc gate.
        text = (REPO / "tools" / "ci.py").read_text(encoding="utf-8")
        match = re.search(r"^COVERAGE_MIN\s*=\s*(\d+)", text, re.MULTILINE)
        return int(match.group(1)) if match else None
    if key == "ui-map-kb":
        return _ui_route_kb("map")
    if key == "ui-results-kb":
        return _ui_route_kb("results")
    raise KeyError(key)


def _classify(rel: str) -> str:
    """``live``, ``exempt`` or ``unclassified`` — the same three-way as citations."""
    if rel in LIVE_DOCS:
        return "live"
    name = rel.split("/")[-1]
    if name in POINT_IN_TIME_DOCS:
        return "exempt"
    return "unclassified"


def _current_version() -> str:
    """The version in this tree, read from the package rather than from a file name.

    A release note whose version equals this one describes the tree being shipped,
    so its numbers are compared. Everything else in :data:`DATED_DOCS` is history.
    Read through the package because that is the same value `_verify_publication.py`
    holds `pyproject.toml` and `CITATION.cff` to; two notions of "the current
    version" would be one too many.
    """
    sys.path.insert(0, str(REPO))
    from mesh_silos import __version__

    return __version__


def _version_in_name(rel: str) -> str | None:
    """``RELEASE_NOTES_0.8.68.md`` -> ``0.8.68``."""
    match = re.fullmatch(r"RELEASE_NOTES_(.+)\.md", rel.split("/")[-1])
    return match.group(1) if match else None


@dataclass
class Finding:
    source: str
    path: str
    line: int
    claimed: int | float
    actual: int | float | None
    is_source_line: bool

    @property
    def ok(self) -> bool:
        return self.is_source_line or self.actual is None or self.claimed == self.actual


def _read(
    rel: str,
    values: dict[str, int | float | None],
) -> tuple[list[Finding], list[tuple[str, int, str]]]:
    """Every attributed and every unattributable quantity in one document.

    Returned rather than accumulated so the caller can decide what to do with
    them: a live document's findings are compared, a dated one's are counted.
    """
    path = REPO / rel
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    claimed_lines: set[int] = set()
    attributed: list[Finding] = []
    unsourced: list[tuple[str, int, str]] = []

    for source in SOURCES:
        for pattern in source.patterns:
            for match in re.finditer(pattern, text):
                line_no = text.count("\n", 0, match.start()) + 1
                if line_no in claimed_lines:
                    continue
                try:
                    claimed = _number(match.group(1))
                except (ValueError, IndexError):
                    continue
                raw = lines[line_no - 1] if line_no - 1 < len(lines) else ""
                is_source_line = (
                    source.key == "tests-collected" and re.search(r"#\s*\d", raw) is not None
                )
                attributed.append(Finding(
                    source=source.key,
                    path=rel,
                    line=line_no,
                    claimed=claimed,
                    actual=values[source.key],
                    is_source_line=is_source_line,
                ))
                claimed_lines.add(line_no)

    for pattern in _OBSERVED:
        for match in re.finditer(pattern, text):
            line_no = text.count("\n", 0, match.start()) + 1
            if line_no in claimed_lines:
                continue
            unsourced.append((rel, line_no, match.group(0).strip()))
            claimed_lines.add(line_no)
    return attributed, unsourced


def _scan() -> tuple[
    list[Finding],
    list[tuple[str, int, str]],
    list[tuple[str, str]],
    list[tuple[str, int]],
]:
    """Attributed quantities, unattributable ones, exemptions, and the dated notes."""
    attributed: list[Finding] = []
    unsourced: list[tuple[str, int, str]] = []
    exempted: list[tuple[str, str]] = []
    dated: list[tuple[str, int]] = []
    values = {source.key: _value(source.key) for source in SOURCES}

    for rel in LIVE_DOCS:
        if not (REPO / rel).is_file():
            unsourced.append((rel, 0, "declared live but missing from the tree"))
            continue
        found, unsourced_here = _read(rel, values)
        attributed.extend(found)
        unsourced.extend(unsourced_here)

    current = _current_version()
    for rel in DATED_DOCS:
        if not (REPO / rel).is_file():
            unsourced.append((rel, 0, "declared dated but missing from the tree"))
            continue
        found, unsourced_here = _read(rel, values)
        if _version_in_name(rel) == current:
            # The note for the version being shipped: the tree it describes is
            # this one, so it is held to it exactly as a living document is.
            attributed.extend(found)
            unsourced.extend(unsourced_here)
        else:
            # Dated: counted so the reader can see the document was read, not
            # compared because a `164 tests` in the 0.1.0 note is not a claim
            # about today. The count covers attributed *and* observed forms —
            # `89%`, `6 silos` — because reporting `0` here would say a release
            # note contains no numbers, which is the opposite of the truth.
            dated.append((rel, len(found) + len(unsourced_here)))

    for rel in sorted(p.name for p in DOCS.glob("*.md")):
        verdict = _classify(f"docs/{rel}")
        if verdict == "exempt":
            exempted.append((rel, POINT_IN_TIME_DOCS[rel]))
    return attributed, unsourced, exempted, dated


def _collect_only() -> int | None:
    """`pytest tests --collect-only -q`, for `--with-collect`."""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests", "--collect-only", "-q"],
        cwd=str(REPO), capture_output=True, text=True, timeout=600,
    )
    match = re.search(r"(\d+)\s+tests?\s+collected", proc.stdout)
    return int(match.group(1)) if match else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true",
                        help="print every quantity found, attributed or not")
    parser.add_argument("--with-collect", action="store_true",
                        help="also run `pytest tests --collect-only` and check the pin against it")
    args = parser.parse_args(argv)

    attributed, unsourced, exempted, dated = _scan()
    wrong = [f for f in attributed if not f.ok]

    if args.list:
        for finding in attributed:
            kind = "SOURCE" if finding.is_source_line else ("OK" if finding.ok else "MISMATCH")
            print(f"  [{kind:8}] {finding.path}:{finding.line}  "
                  f"{finding.source} = {finding.claimed} (source {finding.actual})")
        for rel, line_no, text in unsourced:
            print(f"  [UNSOURCED] {rel}:{line_no}  {text!r}")
        for rel, count in dated:
            print(f"  [DATED   ] {rel}  {count} quantity(ies) not compared — "
                  f"{DATED_DOCS[rel]}")

    pin_ok: bool | None = None
    if args.with_collect:
        collected = _collect_only()
        pin = _pin()
        pin_ok = collected is not None and pin == collected
        print(f"[doc-numbers] pin={pin} collected={collected} -> "
              f"{'OK' if pin_ok else 'MISMATCH'}")

    for finding in wrong:
        print(f"[doc-numbers] MISMATCH {finding.path}:{finding.line} "
              f"{finding.source}: document says {finding.claimed}, "
              f"source says {finding.actual}", file=sys.stderr)

    covered = sum(1 for f in attributed if not f.is_source_line)
    print(
        f"[doc-numbers] {'PASS' if not wrong and pin_ok is not False else 'FAIL'}: "
        f"{covered} quantity(ies) verified against {len(SOURCES)} declared source(s), "
        f"{sum(1 for f in attributed if f.is_source_line)} source declaration(s), "
        f"{len(unsourced)} [UNSOURCED] (listed, not failed), "
        f"{len(exempted)} point-in-time document(s) exempt with a reason, "
        f"{len(dated)} dated release note(s) "
        f"({sum(count for _rel, count in dated)} quantity(ies) not compared)."
    )
    for source in SOURCES:
        print(f"[doc-numbers]   source {source.key}: {source.describes} — {source.command}")

    if wrong or pin_ok is False:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
