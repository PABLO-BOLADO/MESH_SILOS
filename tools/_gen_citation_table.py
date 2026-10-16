"""Generate the citation->symbol expectation table for the test suite.

For every ``file:line`` citation in the claim register, pick the most
distinctive identifier that actually appears on the cited line and emit it as
a literal table. Committing that table turns "is the line non-blank?" into
"does the line still hold the thing the claim names?" -- which is the check
an independent release gate showed was missing. Seven citations pointed at a
non-blank line that did not contain the symbol the claim named; a
non-blankness check passed all seven.

Run from the repo root:  python tools/_gen_citation_table.py

Exits 1 if any citation has no identifier to anchor to and no entry in
MANUAL, so a new claim cannot be added with a silently unanchored
citation. ``tools/`` rather than ``out/`` because ``out/`` is gitignored:
a tool that maintains a committed table has to be committed with it.
"""

from __future__ import annotations

import ast
import io
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mesh_silos.compliance.generators import NOT_IMPLEMENTED, VERIFIED_CONTROLS  # noqa: E402

#: ``path:line``, ``path:start-end`` and the line-independent
#: ``path::symbol`` both anchor; the first two on the start line, the third
#: on a *definition*. ``LICENSE`` is matched so the EUPL claim's licence
#: reference is emitted rather than skipped -- it is a real citation with no
#: line to anchor to.
CITATION = re.compile(
    r"`([\w./\\-]+\.(?:py|json|toml|md|ya?ml)|LICENSE)"
    r"(?:::(?P<symbol>[A-Za-z_]\w*)|:(?P<start>\d+)(?:-(?P<end>\d+))?)?`"
)

#: Identifiers that say nothing about what the line is.
BORING = {
    "self", "return", "import", "from", "def", "class", "if", "else", "elif",
    "for", "while", "try", "except", "raise", "with", "as", "in", "not", "and",
    "or", "None", "True", "False", "str", "int", "bool", "list", "dict",
    "set", "any", "all", "len", "print", "type", "value", "values", "data",
}

#: Citations the auto-picker cannot anchor, keyed by
#: ``(control, path, line)``, mapped to the token chosen by hand.
#: An entry here still gets asserted -- a manual token is not a weaker
#: token, it is a deliberate one.
MANUAL: dict[tuple[str, str, int], str] = {
    # The claim is about the *declared* contract. v0.8.25: this pointed
    # at the Protocol's docstring sentence ("The connector MUST raise
    # ReadOnlyError on any write call."), which meant needing a prose
    # exception in two places that then had to agree. The claim is about
    # the Protocol itself, so it cites the Protocol.
    ("read_only_silos", "mesh_silos/connectors/base.py", 107): "Connector",
    # `mode=ro` is the whole mechanism the claim names -- the SQLite URI
    # flag that makes a write fail inside SQLite. The auto-picker would
    # take "file" out of the f-string, which says nothing. It is the one
    # anchor here that *must* stay a line rather than a ``::symbol``: the
    # claim names a flag inside a function body, not a definition, so the
    # line is the only precise anchor. It has drifted twice (42 -> 66 in
    # v0.8.67); expect to move it again and keep the token.
    ("read_only_silos", "mesh_silos/connectors/sqlite_connector.py", 66): "mode=ro",
    # The EXCLUSION and SPECIAL short-circuits are two adjacent lines in
    # `CandidatePair.promotion`, and the release gate caught a citation
    # pointing at the wrong one of the pair. Auto-picking gives both the
    # same generic token, so swapping the two anchors would still pass.
    # The enum member each line tests is what distinguishes them.
    ("payroll_exclusion", "mesh_silos/core.py", 429): "EXCLUSION",
    ("art9_blocking", "mesh_silos/core.py", 431): "SPECIAL",
    # The claim names ROLE_MATRIX; `EndpointPolicy` is only its type.
    # v0.8.68: the key said 660 while the register cited 738, so the override
    # never applied and the auto-picker silently took the longer, less
    # meaningful token off the same line. The table still passed, because both
    # tokens are on the line -- which is precisely how an unused override goes
    # unnoticed. Keyed to the line the register actually cites now.
    ("backend_rbac", "mesh_silos/backend/auth.py", 738): "ROLE_MATRIX",
    # `payload` is a common word on a `def append` line; the method name
    # is what the claim is really pointing at.
    ("signed_audit_log", "mesh_silos/compliance/signed_audit_log.py", 100): "append",
    # Removed in v0.8.66: this held a key for
    # ("artefact_manifest", "mesh_silos/cli.py", 865) -> "sha_path", which was
    # already stale — the claim cited 1011/1038 while the override named 865, so
    # the override never applied and the anchors had drifted to `total` and
    # `present` in `cmd_uninstall`, which name nothing about a manifest. They now
    # point at `required = [` and `write_checksum_manifest(...)`, whose longest
    # tokens the auto-picker chooses correctly. An override that is silently
    # unused is worse than no override: it reads as a hand-checked anchor.
}


def distinctive(line: str) -> str | None:
    """The most specific identifier on a line, or None if there is none."""
    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", line)
    ranked = [t for t in tokens if t not in BORING and not t.startswith("__")]
    if not ranked:
        return None
    # Longest wins: class/function/constant names beat short keywords.
    return max(ranked, key=len)


def is_prose(source: str, line: int) -> bool:
    """True if the given 1-based line is a comment or part of a docstring.

    An anchor that lands in a docstring is the failure mode that produced
    ``cli.py:538``: a real, non-blank line naming nothing at all. The
    picker refuses those rather than harvesting a long English word out
    of prose and calling it verified.

    Docstring ranges come from the AST and comment lines from the
    tokenizer, so a line that merely *contains* a literal is still code --
    ``f"file:{path}?mode=ro"`` is the mechanism, not a description of it.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None)
        if not body:
            continue
        first = body[0]
        if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
                and first.lineno <= line <= (first.end_lineno or first.lineno)):
            return True
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.COMMENT and tok.start[0] == line:
                return True
    except (tokenize.TokenError, IndentationError):
        pass
    return False


rows: list[str] = []
symbol_rows: list[str] = []
unanchored: list[str] = []
no_line: list[str] = []


def defined_names(source: str) -> set[str]:
    """Names ``source`` defines: functions, classes, assignments, args."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
    return names


for registry in (VERIFIED_CONTROLS, NOT_IMPLEMENTED):
    for key, text in registry.items():
        for m in CITATION.finditer(text):
            rel, start, symbol = m.group(1), m.group("start"), m.group("symbol")
            path = ROOT / rel
            if not path.exists():
                unanchored.append(f"{key}: {rel} does not exist")
                continue
            if symbol is not None:
                # ``path::symbol`` -- line-independent. Verified against the
                # definitions in the file, not against a line number, so it
                # cannot rot when the module grows.
                if symbol not in defined_names(path.read_text(encoding="utf-8")):
                    unanchored.append(
                        f"{key}: {rel}::{symbol} is not a definition in {rel}"
                    )
                    continue
                symbol_rows.append(f'    ("{key}", "{rel}", "{symbol}"),')
                continue
            if start is None:
                # A bare path with no line number cannot be symbol-anchored.
                # The test lists these explicitly as UNANCHORED so a new
                # one is a deliberate decision rather than a silent skip.
                no_line.append(f'    ("{key}", "{rel}"),')
                continue
            n = int(start)
            source = path.read_text(encoding="utf-8")
            lines = source.splitlines()
            if not (1 <= n <= len(lines)):
                unanchored.append(f"{key}: {rel}:{n} out of range")
                continue
            manual = MANUAL.get((key, rel, n))
            if manual is None and is_prose(source, n):
                unanchored.append(
                    f"{key}: {rel}:{n} is prose (comment/docstring), not code -> "
                    f"{lines[n-1].strip()!r}"
                )
                continue
            sym = manual or distinctive(lines[n - 1])
            if sym is None:
                unanchored.append(
                    f"{key}: {rel}:{n} has no distinctive token -> {lines[n-1].strip()!r}"
                )
                continue
            if not re.search(rf"\b{re.escape(sym)}\b", lines[n - 1]):
                unanchored.append(
                    f"{key}: MANUAL token {sym!r} is not on {rel}:{n} -> "
                    f"{lines[n-1].strip()!r}"
                )
                continue
            rows.append(f'    ("{key}", "{rel}", {n}, "{sym}"),')

print("# generated by tools/_gen_citation_table.py -- verify by eye before committing")
print("EXPECTED_CITATION_SYMBOLS = (")
for row in sorted(set(rows)):
    print(row)
print(")")
print()
print("UNANCHORED_CITATIONS = (")
for row in sorted(set(no_line)):
    print(row)
print(")")
print()
print("SYMBOL_CITATIONS = (")
for row in sorted(set(symbol_rows)):
    print(row)
print(")")

if unanchored:
    print()
    print("# NEEDS A MANUAL TOKEN:")
    for line in unanchored:
        print(f"#   {line}")
    sys.exit(1)
print(f"\n# {len(set(rows))} line citations anchored, "
      f"{len(set(symbol_rows))} symbol citations, "
      f"{len(set(no_line))} without a line")