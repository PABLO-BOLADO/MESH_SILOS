"""MESH_SILOS runs and is tested with no container runtime installed.

The product's own documentation says so in two places — "No database server, no
Docker, no cloud account" in the requirements, and "**Docker is not required** —
by the product or by any check here" further down — so it is a claim, and a
claim with no test is a claim that drifts. This pins it.

`Dockerfile` and `docker-compose.yml` **do** ship, and that is not in tension
with any of this: they are one optional way to deploy the server, and
`tools/_verify_real_db_engines.py` carries a `docker run` recipe in its
docstring because a real Postgres and a real MySQL are how that check is
supposed to be run. What must stay true is:

* no code path the product or the suite **executes** invokes a container
  runtime — no ``subprocess`` call to ``docker``/``podman`` and friends;
* the library never *gates* on one being present (no ``which("docker")``
  deciding behaviour, no test skipped because a daemon is absent);
* the recipes stay instructions a human runs, not steps a gate performs.

If this test ever fails, either something started requiring a container runtime
in a path the suite exercises, or a new check was written as a shell-out to
``docker run`` instead of as a recipe. Both are worth stopping: the machine this
project is developed on has no daemon, so such a check would be permanently red
or permanently skipped, and a permanently-red gate is a worse defect than the
staleness it was added to catch — a lesson this repo has already written down
twice, for the CSP step in ``tools/ci.py`` and for the coverage measurement in
``Makefile``.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

#: Names that mean "a container runtime". Matched as whole tokens against the
#: literal argv of a call, so a variable, a comment or a docstring cannot trip it.
_RUNTIME_TOKENS = frozenset({
    "docker", "docker-compose", "podman", "podman-compose", "buildah", "nerdctl", "ctr",
})

#: Where an executed call may live. `mesh_silos` is everything shipped (the REST
#: surface is inside it since v0.8.65); `tools`/`scripts` are the gates the
#: documented workflow runs; `tests` is the suite.
_SCAN = ("mesh_silos", "tools", "scripts", "tests")

#: Call names whose arguments are a command line.
_EXEC_ATTRS = frozenset({
    "run", "Popen", "call", "check_call", "check_output", "system", "popen", "execv",
})


def _source_files() -> list[Path]:
    out: list[Path] = []
    for rel in _SCAN:
        for path in sorted((REPO / rel).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            out.append(path)
    return out


def _string_tokens(node: ast.AST) -> set[str]:
    """Every whitespace-separated token of every string constant under ``node``."""
    tokens: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            tokens.update(child.value.split())
    return tokens


def _executed_runtime_calls(tree: ast.Module) -> list[tuple[int, str]]:
    """``(line, call name)`` for every call whose literal argv names a runtime."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = ""
        if isinstance(func, ast.Attribute):
            name = func.attr
        elif isinstance(func, ast.Name):
            name = func.id
        if name not in _EXEC_ATTRS:
            continue
        argv: set[str] = set()
        for arg in node.args:
            if isinstance(arg, (ast.List, ast.Tuple)):
                argv |= {t for t in _string_tokens(arg) if t}
            elif isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                argv |= set(arg.value.split())
        hit = argv & _RUNTIME_TOKENS
        if hit:
            found.append((node.lineno, f"{name}({', '.join(sorted(hit))})"))
    return found


class TestNoContainerRuntimeIsExecuted(unittest.TestCase):
    def test_no_executed_call_invokes_a_container_runtime(self):
        offenders: list[str] = []
        for path in _source_files():
            rel = path.relative_to(REPO).as_posix()
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            except (SyntaxError, UnicodeDecodeError):
                continue
            for line, call in _executed_runtime_calls(tree):
                offenders.append(f"{rel}:{line} {call}")
        self.assertEqual(
            offenders, [],
            "these calls execute a container runtime, which the product and its "
            "suite must not require:\n  " + "\n  ".join(offenders) +
            "\n\nA docstring recipe a human runs is fine; a subprocess call is not.",
        )

    def test_the_library_does_not_gate_on_a_container_runtime(self):
        # A `which("docker")` in shipped code means behaviour depends on whether
        # a daemon exists on the host, which is the defect shape this project
        # keeps deleting: the disk (or the daemon) deciding the product.
        offenders: list[str] = []
        for path in sorted((REPO / "mesh_silos").rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            for token in _RUNTIME_TOKENS:
                if f'which("{token}")' in text or f"which('{token}')" in text:
                    offenders.append(f"{path.relative_to(REPO).as_posix()}: which({token!r})")
        self.assertEqual(
            offenders, [],
            "shipped code consults a container runtime before deciding what to do:\n  "
            + "\n  ".join(offenders),
        )

    def test_nothing_is_skipped_because_a_container_runtime_is_absent(self):
        # The other half of the same promise: the suite must be complete
        # without a daemon, not quietly smaller.
        offenders: list[str] = []
        for path in sorted((REPO / "tests").rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            for token in _RUNTIME_TOKENS:
                for form in (f'skipIf(not shutil.which("{token}")',
                             f"skipIf(not shutil.which('{token}')",
                             f'skipUnless(shutil.which("{token}")',
                             f"skipUnless(shutil.which('{token}')"):
                    if form in text:
                        offenders.append(f"{path.relative_to(REPO).as_posix()}: {form}")
        self.assertEqual(
            offenders, [],
            "a test is skipped based on the presence of a container runtime:\n  "
            + "\n  ".join(offenders),
        )


class TestTheRecipeFilesAreOptional(unittest.TestCase):
    """They ship, they are documented as optional, and nothing imports them."""

    def test_the_container_files_exist_and_are_addressed_to_an_operator(self):
        for name in ("Dockerfile", "docker-compose.yml"):
            path = REPO / name
            self.assertTrue(path.is_file(), f"{name} is part of what ships")

    def test_the_readme_states_the_requirement_plainly(self):
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertIn("Docker is not required", readme)

    def test_the_requirements_line_names_docker_only_in_the_negative(self):
        """The line an operator reads first must rule Docker *out*.

        It says "Python 3.11+. No database server, no Docker, no cloud account."
        — Docker is named there to be excluded. A future edit that turned that
        into a requirement would be the whole promise changing, so the assertion
        is on the negation rather than on absence.
        """
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        line = next(
            ln for ln in readme.splitlines()
            if "Python 3.11+" in ln
        )
        lowered = line.lower()
        self.assertIn("no docker", lowered)
        # And nothing may require it: no bare "Docker" without the negative.
        self.assertNotIn("requires docker", lowered)
        self.assertNotIn("with docker", lowered)


if __name__ == "__main__":
    unittest.main()
