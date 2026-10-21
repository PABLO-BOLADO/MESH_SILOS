#!/usr/bin/env python3
"""Every ``except`` in ``mesh_silos/``, classified by what it does with the error.

## Why an AST walk and not a grep

A grep for ``except`` finds 227 lines in this package and most of them are
comments *about* an ``except`` that was already fixed (B1's three silent
``continue`` blocks, for instance, are now three comments explaining why they are
gone). A grep cannot tell ``except Exception: pass`` from
``except Exception as exc: logger.warning("...", exc)``, and that distinction is
the entire subject of the BACK-B4 audit's A2 section.

So this walks the tree, and for each handler asks what its body actually does.
Four dispositions, and the audit requires that **not one handler is left
unclassified**:

``reraise``
    It raises. Nothing is swallowed.
``reported``
    It names the error somewhere durable: a ``logger`` call, a counter, a
    ``diagnostics``/``unreadable``/``extras`` field, or a returned payload that
    carries the reason.
``empty-return``
    It returns ``None`` / ``{}`` / ``[]`` **without** recording anything. The
    caller cannot tell this from "there was nothing there" — the defect B1 fixed
    for the connectors, in whatever module it still lives.
``silent``
    Nothing at all: ``pass`` or ``continue``.

``--strict`` exits 1 when an unclassified handler exists, which is how the audit
states its own completeness instead of asserting it in prose.

Run::

    python tools/_audit_silent_failures.py            # the table
    python tools/_audit_silent_failures.py --json     # machine-readable
    python tools/_audit_silent_failures.py --strict   # also fail on `silent`
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PACKAGE = REPO / "mesh_silos"

#: Subtrees that are generated, vendored, or the front's staged export.
_SKIP_PARTS = ("frontend/out", "vendor", "__pycache__")

#: Name fragments that mean "the error reached somewhere durable". Matched
#: against every identifier and string constant in the handler body. Explicit and
#: short on purpose: a loose heuristic would report a bare ``pass`` as reported.
_REPORTERS = (
    "warning", "error", "exception", "critical", "info", "debug",  # logging
    "diagnostics", "unreadable", "extras", "note_failure", "record",
    "report", "append", "stderr", "print",  # print is weak but it is not silent
)


@dataclass
class Handler:
    path: str
    line: int
    kind: str          # the exception tuple as written
    disposition: str   # reraise | reported | empty-return | silent
    evidence: str = ""
    function: str = ""
    comments: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "line": self.line,
            "kind": self.kind,
            "disposition": self.disposition,
            "evidence": self.evidence,
            "function": self.function,
        }


def _iter_files() -> list[Path]:
    out = []
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        if any(part in rel for part in _SKIP_PARTS):
            continue
        out.append(path)
    return out


def _names_in(node: ast.AST) -> set[str]:
    """Identifiers and string constants mentioned anywhere under ``node``."""
    names: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            names.add(child.id.lower())
        elif isinstance(child, ast.Attribute):
            names.add(child.attr.lower())
        elif isinstance(child, ast.Constant) and isinstance(child.value, str):
            names.add(child.value.lower())
    return names


def _describe_body(body: list[ast.stmt]) -> tuple[str, str]:
    """``(disposition, evidence)`` for one handler body."""
    raises = [
        stmt for stmt in body
        if isinstance(stmt, ast.Raise)
        or (
            isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Call)
            and isinstance(stmt.value.func, ast.Name)
            and stmt.value.func.id == "raise_mesh_error"
        )
    ]
    if raises:
        return "reraise", "raises"

    names = _names_in(ast.Module(body=body, type_ignores=[]))
    reported = sorted(n for n in names if any(r in n for r in _REPORTERS))
    if reported:
        return "reported", ", ".join(reported[:4])

    returns = [stmt for stmt in body if isinstance(stmt, ast.Return)]
    if returns:
        node = returns[0]
        value = node.value
        literal = value is None or (
            isinstance(value, (ast.Constant, ast.Dict, ast.List, ast.Tuple))
            and (value is None or getattr(value, "value", None) is None
                 or isinstance(value, (ast.Dict, ast.List, ast.Tuple)))
        )
        if literal:
            return "empty-return", "returns a value that reads as 'nothing there'"
        return "reported", "returns something derived from the error"

    if all(isinstance(stmt, (ast.Pass, ast.Continue)) for stmt in body):
        return "silent", "pass/continue"
    return "silent", "no raise, no report, no return"


def _enclosing_function(tree: ast.AST, lineno: int) -> str:
    best = "<module>"
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.lineno <= lineno <= (node.end_lineno or node.lineno):
                if best == "<module>" or node.lineno > 0:
                    best = node.name
    return best


def scan() -> list[Handler]:
    handlers: list[Handler] = []
    for path in _iter_files():
        rel = path.relative_to(REPO).as_posix()
        try:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
        except (OSError, SyntaxError) as exc:  # pragma: no cover - a broken file
            print(f"[silent] could not parse {rel}: {exc}", file=sys.stderr)
            continue
        lines = source.splitlines()
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            kind = ast.unparse(node.type) if node.type is not None else "bare"
            disposition, evidence = _describe_body(node.body)
            handlers.append(Handler(
                path=rel,
                line=node.lineno,
                kind=kind,
                disposition=disposition,
                evidence=evidence,
                function=_enclosing_function(tree, node.lineno),
                comments=[
                    lines[i - 1].strip()
                    for i in range(max(1, node.lineno - 2), node.lineno)
                    if i <= len(lines) and lines[i - 1].strip().startswith("#")
                ],
            ))
    return handlers


_DISPOSITIONS = ("silent", "empty-return", "reported", "reraise")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--strict", action="store_true",
                        help="exit 1 if any handler is `silent` or `empty-return`")
    parser.add_argument("--only", choices=_DISPOSITIONS + ("all",), default="silent",
                        help="which dispositions to print in the table (default: silent)")
    args = parser.parse_args(argv)

    handlers = scan()
    counts = {d: sum(1 for h in handlers if h.disposition == d) for d in _DISPOSITIONS}
    if args.json:
        print(json.dumps({"counts": counts, "handlers": [h.as_dict() for h in handlers]},
                         indent=2))
        return 1 if args.strict and (counts["silent"] or counts["empty-return"]) else 0

    print(f"[silent] {len(handlers)} except handler(s) in mesh_silos/: "
          + ", ".join(f"{d}={counts[d]}" for d in _DISPOSITIONS))
    print()
    print(f"  {'file:line':<58} {'function':<32} {'kind':<34} disposition")
    print(f"  {'-' * 58} {'-' * 32} {'-' * 34} {'-' * 22}")
    for handler in handlers:
        if args.only != "all" and handler.disposition != args.only:
            continue
        where = f"{handler.path}:{handler.line}"
        print(f"  {where:<58} {handler.function[:32]:<32} {handler.kind[:34]:<34} "
              f"{handler.disposition}: {handler.evidence}")
        for comment in handler.comments:
            print(f"  {'':<58} # {comment[:100]}")
    if counts["silent"] or counts["empty-return"]:
        print()
        print(f"[silent] {counts['silent']} silent and {counts['empty-return']} "
              "empty-return handler(s). Each one is a place where the product cannot "
              "tell 'I could not read it' from 'there is nothing there'.")
        if args.strict:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
