#!/usr/bin/env python3
"""Every living document must be reachable, and no document may point at a
file that is not there (RELEASE-1, G2).

The other two documentation gates check *claims*: ``_verify_doc_citations.py``
resolves ``file:line`` anchors and ``_verify_doc_numbers.py`` compares a
quantity against a source. Neither can see the defect that produced both of the
examples they were written for — a document that **nobody links**, so nobody
reads it and nobody notices when it goes stale. ``docs/APPLIANCE_AUDIT.md``,
``docs/UI_UX_AUDIT.md`` and ``docs/PRODUCT_AUDIT.md`` were each committed and
linked from nowhere at some point; ``README.md`` says so in its own index
section.

This gate asks two questions and nothing else:

* **reachability** — can a reader arrive at this document from ``README.md`` by
  following links? Links may pass through any markdown file (a root document
  counts), and the start is the README because that is where a reader starts.
* **existence** — does every relative link in every scanned document resolve?

## What counts as a link

Markdown ``[text](target)`` only. A path in backticks is *named*, not linked:
it is prose, it may be an example, and treating it as an edge would make the
gate green on a sentence like "see ``docs/FOO.md``" in a paragraph that was
never meant as navigation. ``http(s)``, ``mailto:`` and bare ``#fragment``
targets are ignored, and so is a query string.

## Scope

Scanned: ``README.md`` and every ``*.md`` at the repository root and under
``docs/``. Required to be reachable: every ``*.md`` under ``docs/``. Root
documents are *scanned* but not required — ``SECURITY.md`` and
``CONTRIBUTING.md`` are found from badges and from the GitHub UI, and this gate
has no way to see either.

Run from the repository root::

    python tools/_verify_doc_index.py            # check
    python tools/_verify_doc_index.py --list     # every document and its fate
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import deque
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DOCS = REPO / "docs"
ENTRY = REPO / "README.md"

#: ``[text](target)`` — the target ends at the first whitespace or closing
#: parenthesis. An optional title (``"..."``) after the URL is allowed.
_LINK = re.compile(r"\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^\"']*[\"'])?\s*\)")

_IGNORED_SCHEMES = ("http://", "https://", "mailto:", "tel:", "data:")


def _scanned() -> list[Path]:
    """Every markdown document this gate reads, relative to the repository."""
    found: list[Path] = []
    if ENTRY.is_file():
        found.append(ENTRY)
    found.extend(sorted(p for p in REPO.glob("*.md") if p.name != "README.md"))
    found.extend(sorted(DOCS.rglob("*.md")))
    return found


def _targets(path: Path) -> list[tuple[str, Path | None]]:
    """``(raw target, resolved path or None)`` for every relative link."""
    text = path.read_text(encoding="utf-8", errors="replace")
    out: list[tuple[str, Path | None]] = []
    for match in _LINK.finditer(text):
        raw = match.group(1).strip()
        if not raw or raw.startswith("#"):
            continue
        if raw.lower().startswith(_IGNORED_SCHEMES):
            continue
        target = raw.split("#", 1)[0].split("?", 1)[0]
        if not target:
            continue
        resolved = (path.parent / target).resolve()
        out.append((raw, resolved))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true",
                        help="print every document and whether it is reachable")
    args = parser.parse_args(argv)

    scanned = _scanned()
    if not ENTRY.is_file():
        print("[doc-index] FAIL: README.md is missing; there is no entry point",
              file=sys.stderr)
        return 1

    by_path = {p.resolve(): p for p in scanned}
    edges: dict[Path, list[Path]] = {}
    dead: list[tuple[Path, str]] = []
    for path in scanned:
        resolved_self = path.resolve()
        edges[resolved_self] = []
        for raw, resolved in _targets(path):
            if resolved is None:
                continue
            if not resolved.exists():
                dead.append((path, raw))
                continue
            if resolved in by_path:
                edges[resolved_self].append(resolved)

    # Breadth-first from the README, following only document -> document edges.
    reached: set[Path] = {ENTRY.resolve()}
    queue: deque[Path] = deque([ENTRY.resolve()])
    while queue:
        node = queue.popleft()
        for nxt in edges.get(node, ()):
            if nxt not in reached:
                reached.add(nxt)
                queue.append(nxt)

    required = [p for p in scanned if DOCS in p.parents]
    orphans = [p for p in required if p.resolve() not in reached]

    if args.list:
        for path in scanned:
            rel = path.relative_to(REPO).as_posix()
            mark = "reachable" if path.resolve() in reached else "ORPHAN"
            if DOCS not in path.parents and path.resolve() in reached:
                mark = "root"
            print(f"  [{mark:9}] {rel}")
        for path, raw in dead:
            print(f"  [DEAD     ] {path.relative_to(REPO).as_posix()} -> {raw}")

    total = len(required)
    if dead:
        for path, raw in dead:
            print(f"[doc-index] DEAD LINK {path.relative_to(REPO).as_posix()} -> {raw}",
                  file=sys.stderr)
    if orphans:
        for path in orphans:
            print(f"[doc-index] ORPHAN {path.relative_to(REPO).as_posix()} is reachable "
                  f"from nowhere", file=sys.stderr)

    if dead or orphans:
        print(f"[doc-index] FAIL: {total} documents under docs/, "
              f"{len(orphans)} unreachable, {len(dead)} dead link(s)")
        return 1
    print(f"[doc-index] PASS: {total} documents, every one reachable, 0 dead links")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
