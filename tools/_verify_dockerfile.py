"""Static checks on ``Dockerfile`` and ``docker-compose.yml``.

Why a *static* gate for a container file: this project has no Docker host, so
the image is a shipped artefact nobody can run here. The build was broken for
two releases — ``COPY backend/ ./backend/`` outlived the v0.8.65 move of that
package into ``mesh_silos/backend/``, so every build failed at that instruction
with "file not found in build context". Nothing caught it, because a Dockerfile
is not read by any test and not executed by any machine in this repository.

These checks are the subset of "would this build" that can be decided from the
tree alone, and they are exactly the subset that broke:

1. **Every ``COPY <src>`` source exists** in the build context. This is the one
   that failed. Globs are expanded, and ``--from=<stage>`` copies are checked
   against the stage names instead of the tree.
2. **Every ``--from=<stage>`` names a stage defined earlier.** A typo'd stage is
   another guaranteed build failure.
3. **Ordering: a step that imports third-party packages runs after the install
   that provides them.** ``RUN python scripts/build_ui.py --check`` runs
   ``tools/_verify_csp.py``, which imports ``fastapi.testclient``; placed before
   ``pip install`` it fails with ``ModuleNotFoundError: fastapi`` and reports a
   misleading "CSP does not cover this export". That is the v0.8.48 defect, and
   the rule is narrow on purpose: only the scripts known to import third-party
   packages are constrained.
4. **The ``CMD`` module resolves in the tree and defines the object it names**,
   and **the stage that runs it has the package available** — either a copy of
   the package directory or the installed site-packages.

It cannot check whether the image *works* — that needs a daemon. It says so in
its own output rather than implying otherwise.

Run:  python tools/_verify_dockerfile.py
"""

from __future__ import annotations

import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DOCKERFILE = REPO / "Dockerfile"

#: Scripts run by the Dockerfile that import third-party packages, and therefore
#: must come after the dependency install. ``build_ui.py`` pulls in
#: ``tools/_verify_csp.py`` → ``fastapi.testclient``.
_NEEDS_DEPENDENCIES: tuple[str, ...] = ("scripts/build_ui.py", "scripts/run_tests.py")

#: The instruction that provides those dependencies.
_INSTALL_MARKERS: tuple[str, ...] = ("pip install",)


@dataclass(frozen=True)
class Instruction:
    line_no: int
    text: str


def _instructions(text: str) -> list[Instruction]:
    """Logical instructions: backslash continuations joined, comments dropped.

    A physical-line reading of a Dockerfile is wrong often enough to matter —
    ``RUN pip install --upgrade pip && \\`` continues, and the marker being
    looked for may be on either half.
    """
    out: list[Instruction] = []
    buffer: list[str] = []
    start = 0
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not buffer and (not stripped or stripped.startswith("#")):
            continue
        if not buffer:
            start = number
        if stripped.endswith("\\"):
            buffer.append(stripped[:-1].strip())
            continue
        buffer.append(stripped)
        out.append(Instruction(start, " ".join(buffer).strip()))
        buffer = []
    if buffer:  # pragma: no cover - trailing continuation
        out.append(Instruction(start, " ".join(buffer).strip()))
    return out


def _split(argument: str) -> list[str]:
    try:
        return shlex.split(argument)
    except ValueError:  # pragma: no cover - unbalanced quotes in a Dockerfile
        return argument.split()


def check_copy_sources(repo: Path, instructions: list[Instruction]) -> list[str]:
    """Every COPY source exists, or names a stage defined earlier."""
    problems: list[str] = []
    stages: list[str] = []
    for ins in instructions:
        parts = _split(ins.text)
        if not parts:
            continue
        verb = parts[0].upper()
        if verb == "FROM":
            targets = [p for p in parts[1:] if not p.startswith("--") and p != "AS"]
            if "AS" in parts:
                stages.append(parts[parts.index("AS") + 1].lower())
            elif len(targets) > 1:
                stages.append(targets[-1].lower())
            continue
        if verb != "COPY":
            continue
        flags = [p for p in parts[1:] if p.startswith("--")]
        operands = [p for p in parts[1:] if not p.startswith("--")]
        if len(operands) < 2:  # pragma: no cover - malformed COPY
            problems.append(f"Dockerfile:{ins.line_no}: COPY has no destination: {ins.text!r}")
            continue
        sources = operands[:-1]
        from_stage = next(
            (f.split("=", 1)[1].lower() for f in flags if f.startswith("--from=")), None
        )
        if from_stage is not None:
            if from_stage not in stages:
                problems.append(
                    f"Dockerfile:{ins.line_no}: COPY --from={from_stage} names a stage "
                    f"that is not defined earlier (defined: {stages or 'none'})"
                )
            continue
        for source in sources:
            if source.endswith("/"):
                target = repo / source.rstrip("/")
                if not target.is_dir():
                    problems.append(
                        f"Dockerfile:{ins.line_no}: COPY source directory {source!r} "
                        f"does not exist in the build context"
                    )
                continue
            if any(ch in source for ch in "*?["):
                if not list(repo.glob(source)):
                    problems.append(
                        f"Dockerfile:{ins.line_no}: COPY glob {source!r} matches nothing"
                    )
                continue
            if not (repo / source).exists():
                problems.append(
                    f"Dockerfile:{ins.line_no}: COPY source {source!r} does not exist "
                    f"in the build context"
                )
    return problems


def check_ordering(instructions: list[Instruction]) -> list[str]:
    """A step whose script imports third-party code must follow the install."""
    problems: list[str] = []
    install_at = next(
        (ins.line_no for ins in instructions if any(m in ins.text for m in _INSTALL_MARKERS)),
        None,
    )
    for ins in instructions:
        if not ins.text.upper().startswith("RUN"):
            continue
        for script in _NEEDS_DEPENDENCIES:
            if script not in ins.text:
                continue
            if install_at is None:
                problems.append(
                    f"Dockerfile:{ins.line_no}: {script} runs but no `pip install` "
                    f"appears anywhere in the file"
                )
            elif ins.line_no < install_at:
                problems.append(
                    f"Dockerfile:{ins.line_no}: {script} runs at line {ins.line_no}, "
                    f"before the dependency install at line {install_at}. It imports "
                    f"third-party packages, so it will fail with ModuleNotFoundError "
                    f"and report the wrong cause."
                )
    return problems


def check_runtime(repo: Path, instructions: list[Instruction]) -> list[str]:
    """The CMD's module must resolve, and its stage must be able to import it."""
    problems: list[str] = []
    cmd = next(
        (ins for ins in instructions if ins.text.upper().startswith(("CMD", "ENTRYPOINT"))),
        None,
    )
    if cmd is None:
        problems.append("Dockerfile: no CMD or ENTRYPOINT; the image would exit immediately")
        return problems

    # `["uvicorn", "mesh_silos.serve:app", ...]` — find the module:attribute token.
    module = None
    for token in _split(cmd.text.split(None, 1)[1] if " " in cmd.text else ""):
        candidate = token.strip('",[]')
        if re.fullmatch(r"[\w.]+:[\w]+", candidate):
            module = candidate
            break
    if module is None:
        problems.append(
            f"Dockerfile:{cmd.line_no}: could not find a `module:attribute` argument in "
            f"the CMD: {cmd.text!r}"
        )
        return problems

    module_path, attribute = module.split(":", 1)
    relative = Path(*module_path.split("."))
    source = repo / relative
    file_path = None
    for candidate in (repo / f"{relative}.py", source / "__init__.py"):
        if candidate.is_file():
            file_path = candidate
            break
    if file_path is None:
        problems.append(
            f"Dockerfile:{cmd.line_no}: the CMD names {module!r} but "
            f"{module_path.replace('.', '/')}.py does not exist in the tree"
        )
        return problems
    text = file_path.read_text(encoding="utf-8", errors="replace")
    if not re.search(rf"^{attribute}\s*[:=]", text, re.MULTILINE):
        problems.append(
            f"Dockerfile:{cmd.line_no}: {file_path.relative_to(repo)} does not define "
            f"{attribute!r} at module level, so {module!r} would fail to import"
        )

    package = module_path.split(".")[0]
    has_copy = any(
        ins.text.upper().startswith("COPY") and f"/{package}" in ins.text for ins in instructions
    )
    has_site_packages = any("site-packages" in ins.text for ins in instructions)
    if not (has_copy or has_site_packages):
        problems.append(
            f"Dockerfile: {module!r} must be importable in the runtime stage, but no "
            f"COPY brings /{package} in and site-packages is not copied either"
        )
    return problems


def check_compose_agrees(repo: Path) -> list[str]:
    """``docker-compose.yml`` must serve the same app the Dockerfile does."""
    compose = repo / "docker-compose.yml"
    if not compose.is_file():
        return []
    text = compose.read_text(encoding="utf-8", errors="replace")
    if "mesh_silos.serve:app" not in text:
        return [
            "docker-compose.yml does not reference mesh_silos.serve:app; the compose "
            "path and the image path have diverged"
        ]
    return []


def main(argv: list[str] | None = None) -> int:
    if not DOCKERFILE.is_file():  # pragma: no cover - repo layout guard
        print("[dockerfile] FAIL: no Dockerfile at the repository root")
        return 1
    instructions = _instructions(DOCKERFILE.read_text(encoding="utf-8"))
    problems = [
        *check_copy_sources(REPO, instructions),
        *check_ordering(instructions),
        *check_runtime(REPO, instructions),
        *check_compose_agrees(REPO),
    ]
    if problems:
        print("[dockerfile] FAIL:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    stages = sum(1 for i in instructions if i.text.upper().startswith("FROM"))
    copies = sum(1 for i in instructions if i.text.upper().startswith("COPY"))
    print(
        f"[dockerfile] PASS: {len(instructions)} instruction(s), {stages} stage(s), "
        f"{copies} COPY — every source exists, the ordering rule holds, and the CMD "
        f"resolves in the tree."
    )
    print(
        "[dockerfile] NOTE: this proves the file is *consistent with the tree*, not "
        "that the image builds. No daemon exists on this machine; the image has "
        "never been built."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
