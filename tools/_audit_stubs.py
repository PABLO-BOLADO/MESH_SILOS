"""Find stub-shaped code, and tell the legitimate cases apart from the debt.

The project rule is "no stubs". Prose cannot enforce that, and grep cannot
either: `raise NotImplementedError` is the correct way to write an abstract
hook that a template-method base expects its subclasses to fill, and `...` is
the correct body for a `Protocol` method that is never executed. A checker that
flags those is a checker people learn to ignore, which is how a real stub
survives — the same failure this repo already records for the compliance
controls and the citation anchors.

So this walks the AST and classifies by **reachability**, not by spelling:

``dead-end``
    A function whose whole body is ``pass``, ``...`` or ``raise
    NotImplementedError``, in a class that has **no concrete override** anywhere
    in the scanned tree. Calling it does nothing or crashes, and nothing fills
    it in. This is a stub.

``interface``
    The same shape, but it is legitimately abstract: a ``Protocol`` method (never
    executed), or a hook that at least one subclass in the tree overrides
    (a template method). Not debt — reported for review, not as a failure.

Also checked, because they are the other shapes a promise takes:

``phantom-export``
    A name in ``__all__`` that the module does not define. Importing
    ``from mod import *`` then raises ``AttributeError`` at the caller, so the
    module advertises something it does not have.

``empty-module``
    A module with a docstring and nothing else. Either it is a package marker
    (``__init__.py``, fine) or it is a placeholder that says a capability is
    coming.

``todo-placeholder``
    A string constant containing a fill-me-in marker (``__TODO__``, ``TODO:``,
    ``FIXME``). Rendered into an artefact, that is a promise in the output.

Usage::

    python tools/_audit_stubs.py            # exit 1 if any dead-end is found
    python tools/_audit_stubs.py --all      # also print the interface cases
    python tools/_audit_stubs.py --json     # machine-readable
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: Directories scanned for stub-shaped code. `backend` is absent because the
#: REST surface now lives at `mesh_silos/backend`; a bare `backend` here would
#: silently scan nothing, which is the failure mode this file exists to avoid.
SCAN_ROOTS = ("mesh_silos",)

#: Text that marks a constant as an unfilled value the *product* emits. Kept
#: deliberately narrow, because a marker that fires on legitimate text is a
#: marker people learn to disable — the same reasoning as the citation-anchor
#: test.
#:
#: ``__TODO__`` is the project's own invented placeholder, so it can only mean
#: one thing.
#:
#: Deliberately *not* included, after each produced a false positive on the
#: first run:
#:
#: * ``XXX`` — matched nothing useful, and sits one character away from the
#:   ``W19.XXXA``-style ICD-10 codes in the multi_vertical fixture.
#: * ``<your_data_source>`` and ``changeme`` — that is how a generated file
#:   *instructs a user* (``-d <your_data_source>`` in a comment header), which
#:   is documentation, not an unfilled value. Publication-time placeholders are
#:   the concern of ``tools/_verify_publication.py``, which scans for exactly
#:   those two strings and three others; duplicating that check here only added
#:   prose noise.
_TODO_MARKERS = re.compile(r"__TODO__|\bTODO:\s|\bFIXME:", re.IGNORECASE)

#: Placeholders that are deliberate, with the reason. Same shape as the skips in
#: `.bandit`: an exception is allowed only where the reason is written down
#: beside it, so the next reader can decide whether the reason still holds.
#:
#: Keyed by ``(path, marker)`` rather than by path alone, because a *new*
#: placeholder in an already-excused file is exactly the case this must still
#: catch.
ALLOWED_PLACEHOLDERS: dict[tuple[str, str], str] = {
    (
        "mesh_silos/compliance/identity.py",
        "__TODO__: controller name",
    ): (
        "The DPA's Controller field with no value supplied. A DPA that invents "
        "a Controller asserts a processing relationship between parties nobody "
        "named, in the document whose function is to record who they are, so "
        "the fallback is deliberately unmistakable. Settable with "
        "`--controller`; tests/unit/test_artefact_set.py asserts both the marker "
        "and that the flag clears it."
    ),
    (
        "mesh_silos/compliance/identity.py",
        "__TODO__: project name",
    ): (
        "The DPIA/ENS Project field with no value supplied. This shipped as the "
        "literal string 'default', which a reader cannot distinguish from a "
        "project genuinely called 'default'. Settable with `--project-name`."
    ),
}

#: Names that are legitimately empty bodies.
_EMPTY_STMTS = (ast.Pass,)

_PROTOCOL_BASES = {"Protocol", "ABC", "ABCMeta"}


@dataclass
class Finding:
    kind: str
    path: str
    line: int
    qualname: str
    detail: str

    def render(self) -> str:
        return f"{self.kind:18} {self.path}:{self.line}  {self.qualname}  — {self.detail}"


@dataclass
class ModuleFacts:
    path: str
    #: qualnames of every function defined (for override detection)
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = field(default_factory=dict)
    #: qualname -> is it an empty body?
    empty: dict[str, str] = field(default_factory=dict)
    #: qualname of classes and their direct base names
    classes: dict[str, list[str]] = field(default_factory=dict)
    #: class qualname -> does it (transitively) inherit a name in _PROTOCOL_BASES
    protocol_classes: set[str] = field(default_factory=set)
    #: method qualname -> enclosing class qualname
    owner: dict[str, str] = field(default_factory=dict)
    all_names: list[tuple[str, int]] = field(default_factory=list)
    defined_names: set[str] = field(default_factory=set)
    docstring_only: bool = False


def _is_empty_body(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    """Return a short reason the body is empty, or None if it does real work."""
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]           # drop the docstring
    if not body:
        return "docstring only"
    if len(body) != 1:
        return None
    stmt = body[0]
    if isinstance(stmt, _EMPTY_STMTS):
        return "pass"
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) \
            and stmt.value.value is Ellipsis:
        return "..."
    if isinstance(stmt, ast.Raise) and stmt.exc is not None:
        exc = stmt.exc
        name = ""
        if isinstance(exc, ast.Call):
            exc = exc.func
        if isinstance(exc, ast.Name):
            name = exc.id
        elif isinstance(exc, ast.Attribute):
            name = exc.attr
        if name == "NotImplementedError":
            return "raise NotImplementedError"
    return None


def _collect(tree: ast.Module, path: str) -> ModuleFacts:
    facts = ModuleFacts(path=path)

    def walk(node: ast.AST, prefix: str, enclosing: str | None) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                q = f"{prefix}{child.name}"
                facts.functions[q] = child
                if enclosing is not None:
                    facts.owner[q] = enclosing
                reason = _is_empty_body(child)
                if reason is not None:
                    facts.empty[q] = reason
                walk(child, f"{q}.", enclosing)
            elif isinstance(child, ast.ClassDef):
                q = f"{prefix}{child.name}"
                bases = []
                for b in child.bases:
                    if isinstance(b, ast.Name):
                        bases.append(b.id)
                    elif isinstance(b, ast.Attribute):
                        bases.append(b.attr)
                facts.classes[q] = bases
                if _PROTOCOL_BASES & set(bases):
                    facts.protocol_classes.add(q)
                walk(child, f"{q}.", q)
            else:
                walk(child, prefix, enclosing)

    walk(tree, "", None)

    # __all__
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "__all__":
                    if isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
                        for elt in node.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                facts.all_names.append((elt.value, elt.lineno))

    # Every module-level binding, so a phantom export can be told from a re-export.
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            facts.defined_names.add(node.name)
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    facts.defined_names.add(tgt.id)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name):
                facts.defined_names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                facts.defined_names.add(alias.asname or alias.name.split(".")[0])
            # `from .errors import X` binds the *submodule* `errors` on this
            # package as well as `X`, because importing a submodule sets it as
            # an attribute of its parent. Missing this reported a phantom export
            # for a name that was in fact bound.
            if isinstance(node, ast.ImportFrom) and node.level and node.module:
                facts.defined_names.add(node.module.split(".")[0])

    body = [s for s in tree.body
            if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
                    and isinstance(s.value.value, str))]
    facts.docstring_only = not body
    return facts


def _resolve_protocol(cls: str, facts: dict[str, ModuleFacts]) -> bool:
    """Does this class inherit a structural-typing base, transitively?"""
    seen: set[str] = set()
    stack = [cls]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        for module_facts in facts.values():
            if current in module_facts.protocol_classes:
                return True
            if current in module_facts.classes:
                stack.extend(module_facts.classes[current])
    return False


def _overridden_elsewhere(qualname: str, module_path: str, facts: dict[str, ModuleFacts]) -> bool:
    """Is this method implemented by some other class in the tree?

    Matches on the trailing name, deliberately: a hook called ``_open`` in a
    base and ``_open`` in three subclasses is one contract, and asking the
    checker to resolve MROs across files would trade a useful signal for
    precision nobody reads. A same-named method anywhere else is enough to make
    the claim "subclasses fill this in" true, which is all a reviewer needs.
    """
    leaf = qualname.rsplit(".", 1)[-1]
    for path, module_facts in facts.items():
        for other, node in module_facts.functions.items():
            if other.rsplit(".", 1)[-1] != leaf:
                continue
            if path == module_path and other == qualname:
                continue
            if _is_empty_body(node) is None:
                return True
    return False


def audit_file(path: Path, rel: str) -> tuple[list[Finding], ModuleFacts]:
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=rel)
    except (SyntaxError, UnicodeDecodeError) as exc:
        return [Finding("parse-error", rel, getattr(exc, "lineno", 0) or 0, rel, str(exc))], ModuleFacts(rel)

    facts = _collect(tree, rel)
    return [], facts


def analyse(roots: tuple[str, ...]) -> tuple[list[Finding], list[Finding]]:
    """Return ``(failures, reviewable)``.

    ``roots`` may be directory names relative to the repository or absolute
    paths. Absolute ones exist so a test can scan a temporary tree containing
    the exact fragment under question — the classifier is the valuable part of
    this file, and a classifier nobody can test is a classifier nobody trusts.
    """
    files: dict[str, ModuleFacts] = {}
    raw: dict[str, ast.Module] = {}
    for root in roots:
        base = Path(root)
        if not base.is_absolute():
            base = REPO / base
        for path in sorted(base.rglob("*.py")):
            try:
                rel = str(path.relative_to(REPO)).replace("\\", "/")
            except ValueError:
                rel = path.name
            if "__pycache__" in rel:
                continue
            errors, facts = audit_file(path, rel)
            if errors:
                continue
            files[rel] = facts
            raw[rel] = ast.parse(path.read_text(encoding="utf-8"), filename=rel)

    failures: list[Finding] = []
    reviewable: list[Finding] = []

    for rel, facts in files.items():
        # --- a package that resolves its submodules lazily (PEP 562) -------
        # `__all__` naming submodules is correct for a package like
        # mesh_silos.backend, provided it defines `__getattr__` to resolve
        # them. Without that, the names are phantom exports; with it, they are
        # the documented surface. Checked before the generic scan so the two do
        # not contradict each other.
        lazy_submodules = any(
            (isinstance(n, ast.FunctionDef) and n.name == "__getattr__")
            for n in ast.iter_child_nodes(raw[rel])
        )

        # --- dead-end vs interface -------------------------------------
        for qualname, reason in sorted(facts.empty.items()):
            node = facts.functions[qualname]
            owner = facts.owner.get(qualname)
            if owner is not None and _resolve_protocol(owner, files):
                reviewable.append(Finding(
                    "interface", rel, node.lineno, qualname,
                    f"{reason} — Protocol/ABC base, never executed",
                ))
                continue
            if owner is not None and _overridden_elsewhere(qualname, rel, files):
                reviewable.append(Finding(
                    "interface", rel, node.lineno, qualname,
                    f"{reason} — template-method hook, overridden by a subclass",
                ))
                continue
            if owner is None and qualname.rsplit(".", 1)[-1].startswith("_"):
                # A private, never-overridden module function with an empty
                # body is still a dead end; keep it as a failure.
                pass
            failures.append(Finding(
                "dead-end", rel, node.lineno, qualname,
                f"{reason} and nothing overrides it — this is the stub",
            ))

        # --- phantom __all__ -------------------------------------------
        for name, lineno in facts.all_names:
            if name in facts.defined_names:
                continue
            if lazy_submodules:
                # The package resolves it through `__getattr__` on demand.
                reviewable.append(Finding(
                    "lazy-export", rel, lineno, name,
                    "in __all__, not imported eagerly; resolved by __getattr__",
                ))
                continue
            failures.append(Finding(
                "phantom-export", rel, lineno, name,
                "in __all__ but not defined here and nothing resolves it",
            ))

        # --- empty module ----------------------------------------------
        if facts.docstring_only and not rel.endswith("__init__.py"):
            tree = raw[rel]
            failures.append(Finding(
                "empty-module", rel, 1, rel,
                f"docstring only: {(ast.get_docstring(tree) or '')[:70]!r}",
            ))

        # --- fill-me-in markers in constants ---------------------------
        for node in ast.walk(raw[rel]):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if not _TODO_MARKERS.search(node.value):
                    continue
                excuse = next(
                    (reason for (excused_path, marker), reason in ALLOWED_PLACEHOLDERS.items()
                     if excused_path == rel and marker in node.value),
                    None,
                )
                if excuse is not None:
                    reviewable.append(Finding(
                        "documented-placeholder", rel, node.lineno, "<str>",
                        f"{node.value[:40]!r} — allowed: {excuse}",
                    ))
                    continue
                failures.append(Finding(
                    "todo-placeholder", rel, node.lineno, "<str>",
                    repr(node.value[:70]),
                ))

    return failures, reviewable


def main(argv: list[str] | None = None) -> int:
    # The report uses an em dash, and the Windows console defaults to cp1252,
    # where that character does not exist — the tool crashed on its own output
    # the first time it had findings to print. Reconfigure rather than degrade
    # the message to ASCII: a checker that cannot print its findings is a
    # checker nobody runs.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover - non-reconfigurable stream
        pass

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="also print the interface cases")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument(
        "--scan",
        action="append",
        default=None,
        metavar="DIR",
        help=(
            "Scan this directory instead of the shipped roots. Repeatable, and "
            "absolute paths are accepted. Exists so tests can scan a temporary "
            "tree holding one exact fragment."
        ),
    )
    args = ap.parse_args(argv)

    roots = tuple(args.scan) if args.scan else SCAN_ROOTS
    failures, reviewable = analyse(roots)

    if args.json:
        print(json.dumps(
            {"failures": [asdict(f) for f in failures],
             "reviewable": [asdict(f) for f in reviewable]},
            indent=2,
        ))
        return 1 if failures else 0

    by_kind: dict[str, list[Finding]] = {}
    for f in failures:
        by_kind.setdefault(f.kind, []).append(f)

    print(f"[stubs] scanned {len(roots)} root(s): {', '.join(roots)}")
    if failures:
        for kind in sorted(by_kind):
            print(f"\n--- {kind} ({len(by_kind[kind])}) ---")
            for f in sorted(by_kind[kind], key=lambda x: (x.path, x.line)):
                print("  " + f.render())
    else:
        print("[stubs] no dead ends, no phantom exports, no empty modules, "
              "no fill-me-in constants")

    if args.all:
        print(f"\n--- reviewable interfaces ({len(reviewable)}; not failures) ---")
        for f in sorted(reviewable, key=lambda x: (x.path, x.line)):
            print("  " + f.render())

    print(f"\n[stubs] {len(failures)} failure(s), {len(reviewable)} reviewable interface(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
