#!/usr/bin/env python3
"""Every ``file:line`` citation in a *living* document must resolve (K2).

The claim register (``mesh_silos/compliance/generators.py``) has its citations
checked by ``tests/unit/test_compliance_claims.py``; the compliance package's own
prose citations by ``tests/unit/test_compliance_citations_wide.py``. ``docs/``
had **no** such check, so ``docs/RUNBOOK.md`` accumulated ~13 anchors that point
at lines which moved, or at code that no longer exists — a reader following the
runbook lands on the wrong line and cannot tell.

This tool closes that hole. For each citation in a **living** document it
requires:

* the cited file exists;
* the cited line is within the file and **not blank**;
* for the ``path::symbol`` form, the symbol names a real definition in that file.

## Living vs point-in-time documents

A runbook, an architecture note and a security note describe the tree **as it
is**, so their citations must resolve today. An *audit* of a past revision does
not: ``docs/APPLIANCE_AUDIT.md`` opens with "Revision: `d959a81`" and its
``app.py:2159`` anchors are correct *for that revision*; re-pointing them at the
current tree would make the document lie about what it reviewed. So the two sets
are declared here explicitly:

* :data:`LIVE_DOCS` — citations must resolve;
* :data:`POINT_IN_TIME_DOCS` — citations are exempt, **each with a reason**;
* a document with citations that is in **neither** set fails the gate, so adding
  a new document forces the decision rather than defaulting to "unchecked".

## What is not a citation

Anchors to a non-code file (``LICENSE``, ``pyproject.toml``) and the
``<file>::<symbol>`` form are handled; a bare ``:123`` with no path is not a
citation and is ignored, because it cannot be resolved without guessing the file.

Run from the repo root::

    python tools/_verify_doc_citations.py            # check, exit 1 on a bad citation
    python tools/_verify_doc_citations.py --list     # print every citation and its fate
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

DOCS = ROOT / "docs"

#: ``path:line``, ``path:start-end`` and the line-independent ``path::symbol``.
#: The path is any ``*.py``/``LICENSE``/``*.toml``/``*.json``/``*.md`` reference;
#: only ``.py`` carries a line to check.
CITATION = re.compile(
    r"`?([\w./\\-]+\.(?:py|json|toml|md|ya?ml)|LICENSE)"
    r"(?:::(?P<symbol>[A-Za-z_]\w*)|:(?P<start>\d+)(?:-(?P<end>\d+))?)?`?"
)

#: Directories a short ``foo.py`` citation is resolved against, in order.
_SEARCH_BASES = (
    "",
    "mesh_silos",
    "mesh_silos/backend",
    "mesh_silos/matching",
    "mesh_silos/matching/workers",
    "mesh_silos/connectors",
    "mesh_silos/compliance",
    "mesh_silos/profiling",
    "mesh_silos/profilers",
    "mesh_silos/security",
    "mesh_silos/slm",
    "mesh_silos/slm/train",
    "mesh_silos/viz",
    "tests",
    "tests/unit",
    "tests/integration",
    "tools",
    "scripts",
)

#: Documents that describe the tree **as it is**: every citation must resolve.
LIVE_DOCS: tuple[str, ...] = (
    "ARCHITECTURE.md",
    "BACKEND_AUDIT.md",
    "ENGINE.md",
    "PERFORMANCE.md",
    "RELEASED.md",
    "RUNBOOK.md",
    "SECURITY.md",
    "UI_DESIGN.md",
    "USER_GUIDE.md",
)

#: Documents pinned to a named past revision, or that are not descriptions of the
#: tree at all (a prompt, a plan, a verbatim log). Their citations are correct
#: *for that moment* and re-pointing them would misdescribe the record. Each
#: entry says which and why it is exempt.
POINT_IN_TIME_DOCS: dict[str, str] = {
    "ANTI_SLOP.md": "worked examples of past defects; anchors are illustrative, not live",
    "APPLIANCE_AUDIT.md": "audit of revision d959a81; anchors are true for that revision",
    "AUDIT.md": "point-in-time defect register; anchors describe the reviewed revision",
    "CLOSURE_BACK.md": "this band's own report; its anchors are moment-in-time evidence",
    "CLOSURE_FRONT.md": "the front band's own report; not this band's document",
    "CONVERSATION_LOG.md": "verbatim log; its anchors are quotes, not live references",
    "DESIGN.md": "front band's design note; not this band's document",
    "FAQ.md": "front band's document; not this band's document",
    "FINE_TUNE.md": "training guide with example paths; anchors are illustrative",
    "GOAL_PROMPT_FINAL.md": "a prompt, not a description of the tree",
    "IMPROVEMENT_PLAN.md": "plan written against a measured revision; line anchors date from it",
    "ITINERARY.md": "a work itinerary, not a description of the tree",
    "LOOSE_ENDS.md": "a running note of loose ends; anchors are captured as found",
    "MASTER_PROMPT.md": "a prompt, not a description of the tree",
    "MASTER_PROMPT_PRODUCTION.md": "a prompt, not a description of the tree",
    "PRODUCT_AUDIT.md": "scored audit of a past revision",
    "ROADMAP.md": "historical roadmap; line anchors date from when it was written",
    "UI_UX_AUDIT.md": "front band's audit; not this band's document",
    "UPGRADE_AUDIT.md": "debt audit of a past revision",
    "VERIFICATION_PLAN.md": "verification plan of a past revision",
}

#: Documents with citations that are neither live nor declared point-in-time,
#: mapped to the decision pending. Empty: every document is classified.
UNDECIDED: dict[str, str] = {}


def _defined_names(path: Path) -> set[str]:
    """Names a ``path::symbol`` citation may legitimately point at.

    Functions, classes, and module/class-level assignments — the shapes a claim
    cites as "the thing this is". Parsed with ``ast`` so a mention inside a
    docstring or a comment is not mistaken for a definition.
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                names.update(_target_names(target))
        elif isinstance(node, ast.AnnAssign):
            names.update(_target_names(node.target))
    return names


def _target_names(node: ast.AST) -> set[str]:
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, (ast.Tuple, ast.List)):
        out: set[str] = set()
        for elt in node.elts:
            out.update(_target_names(elt))
        return out
    return set()


def _resolve(rel: str) -> Path | None:
    """The file a citation names, trying the literal path then the package bases.

    A citation is written the way a reader thinks about the tree: sometimes
    ``mesh_silos/core.py``, sometimes ``core.py`` or ``backend/app.py`` from a
    document whose subject is the package. So both forms are tried — the literal
    path first, then each base — before the citation is declared missing. A
    ``../foo.py`` (relative to ``docs/``) is unwrapped first, since a document
    citing a sibling of the repo root means ``foo.py``.
    """
    rel = rel.replace("\\", "/")
    if rel.startswith("../"):
        rel = rel[len("../") :]
    candidates = [rel]
    if not rel.startswith("mesh_silos/") and not rel.startswith("tests/") and not rel.startswith("tools/"):
        candidates += [f"{base}/{rel}" for base in _SEARCH_BASES if base]
    for candidate in candidates:
        path = ROOT / candidate
        if path.is_file():
            return path
    return None


def _citations(text: str) -> list[tuple[str, str | None, int | None, int | None]]:
    """``(path, symbol, start, end)`` for every citation in ``text``."""
    out: list[tuple[str, str | None, int | None, int | None]] = []
    for m in CITATION.finditer(text):
        rel = m.group(1)
        symbol = m.group("symbol")
        start = int(m.group("start")) if m.group("start") else None
        end = int(m.group("end")) if m.group("end") else None
        out.append((rel, symbol, start, end))
    return out


def check_text(text: str, *, doc: str) -> list[str]:
    """Problems with the citations in ``text`` (``doc`` names them in the message)."""
    problems: list[str] = []
    for rel, symbol, start, end in _citations(text):
        target = _resolve(rel)
        if target is None:
            # A citation to a doc that genuinely lives outside the tree (a URL,
            # a sibling repo) is not this gate's business; but a ``.py`` that
            # does not resolve is.
            if rel.endswith(".py"):
                problems.append(f"{doc}: cites `{rel}` which does not exist in the tree")
            continue
        if symbol is not None:
            defined = _defined_names(target)
            if symbol not in defined:
                problems.append(
                    f"{doc}: cites `{rel}::{symbol}` but that file does not define {symbol!r}"
                )
            continue
        if start is None:
            continue
        lines = target.read_text(encoding="utf-8").splitlines()
        for cited in (start, end):
            if cited is None:
                continue
            if not (1 <= cited <= len(lines)):
                problems.append(
                    f"{doc}: cites `{rel}:{cited}` but that file has only {len(lines)} lines"
                )
            elif not lines[cited - 1].strip():
                problems.append(f"{doc}: cites `{rel}:{cited}` which is a blank line")
    return problems


def _documents() -> list[Path]:
    return sorted(p for p in DOCS.glob("*.md"))


def all_problems() -> list[str]:
    """Every problem across the living documents, plus any unclassified doc."""
    problems: list[str] = []
    for path in _documents():
        name = path.name
        text = path.read_text(encoding="utf-8")
        has_citations = any(rel.endswith(".py") for rel, _s, _a, _b in _citations(text))
        if name in LIVE_DOCS:
            problems.extend(check_text(text, doc=name))
        elif name in POINT_IN_TIME_DOCS:
            continue
        elif name in UNDECIDED:
            continue
        elif has_citations:
            problems.append(
                f"{name}: has `file:line` citations but is classified neither LIVE nor "
                f"POINT_IN_TIME. Add it to LIVE_DOCS (anchors must resolve) or to "
                f"POINT_IN_TIME_DOCS with a reason."
            )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true", help="print every citation in a living doc")
    args = parser.parse_args(argv)

    if args.list:
        for path in _documents():
            if path.name not in LIVE_DOCS:
                continue
            for rel, symbol, start, end in _citations(path.read_text(encoding="utf-8")):
                anchor = f"::{symbol}" if symbol else (f":{start}" + (f"-{end}" if end else ""))
                print(f"  {path.name}: {rel}{anchor}")
        return 0

    problems = all_problems()
    if problems:
        print(f"[doc-citations] FAIL: {len(problems)} problem(s)")
        for p in problems:
            print(f"  - {p}")
        return 1
    live = ", ".join(LIVE_DOCS)
    print(
        f"[doc-citations] PASS: every citation in {len(LIVE_DOCS)} living document(s) resolves "
        f"({live}); {len(POINT_IN_TIME_DOCS)} point-in-time document(s) exempt with a reason."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
