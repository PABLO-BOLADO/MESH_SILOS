#!/usr/bin/env python3
"""MESH_SILOS local-first CI gate.

One entry point, usable from three places:

  * locally, from a checkout:      ``python tools/ci.py all``
  * from the Makefile-style habit: ``python tools/ci.py lint unit``
  * there is no hosted CI:         you run these by hand

The script deliberately shells out to the *real* tools (ruff, pytest,
npm) instead of re-implementing them, so it runs exactly the commands a
reviewer would run by hand.

Design rules for this gate:

* **It fails when a step fails.** There is no ``|| true``, no
  ``allow_failure``, no error swallowing. ``main()`` returns 1 on the
  first failing step and the process exit code is what CI reads.
* **Unit and integration are separate steps** so a slow end-to-end
  regression is distinguishable from a pure-logic break.
* **The LLM is optional.** ``llama-cpp-python`` needs CMake plus a C
  toolchain to build, so it is not installable everywhere. The four
  tests that ``mock.patch("llama_cpp.Llama", ...)`` cannot even collect
  a patch target without it are deselected *only* when the module is
  genuinely absent; when it is installed, every test runs.
* **The frontend is a separate job** (needs Node, not Python).
* **The budgets are steps, not documents.** A performance number that lives
  in prose is a wish; ``budget`` runs the four tools whose ceilings bite, and
  asserts *counts and bytes* rather than durations, because a duration is a
  benchmark for one laptop and a count is a property of the code.

Subcommands::

    lint         ruff check (repo policy: F,E,I,B). No formatter: see
                 step_lint() for why ``ruff format`` is deliberately absent.
    unit         pytest tests/unit
    integration  pytest tests/integration
    frontend     npm run lint + tsc --noEmit + npm run build
                 (the CSP hash sync lives in scripts/build_ui.py: the
                 build is not byte-reproducible, so committed hashes
                 cannot be checked against a fresh build)
    budget       the written performance budgets: rows, tables, SQL
                 statements per column, and response bytes per API route
    coverage     the whole suite under coverage, gated on COVERAGE_MIN
    live         the whole product against live database engines (opt-in)
    browser      the four browser journeys (opt-in: needs a browser binary)
    all          lint + unit + integration + budget + deps + dockerfile
                 + docs + coverage

Flags::

    --keep-going  run every step even if an earlier one failed
                  (default: stop at the first failure)
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"

# ``backend`` is not listed in [tool.setuptools] packages, so it is not
# importable from an installed wheel -- only from the source tree.
# Every child process therefore gets the repo root on PYTHONPATH.
CHILD_ENV = {
    **os.environ,
    "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
    # Prevents pyc writes into the tree on read-only CI mounts and keeps
    # test collection deterministic across runs.
    "PYTHONDONTWRITEBYTECODE": "1",
}

# Tests that require a *real* importable ``llama_cpp`` module. They mock
# ``llama_cpp.Llama``, and ``mock.patch`` resolves the target by importing
# it -- without the module the patch target cannot be resolved and the
# test errors out with ModuleNotFoundError instead of skipping.
# These live in mesh_silos/slm/reasoner.py's own unit tests; nothing else.
LLAMA_CPP_TESTS = (
    "tests/unit/test_semantic_reasoner.py::TestSemanticReasonerInProcess::test_health_returns_true_after_load",
    "tests/unit/test_semantic_reasoner.py::TestSemanticReasonerInProcess::test_successful_response_is_parsed",
    "tests/unit/test_semantic_reasoner.py::TestSemanticReasonerInProcess::test_inference_failure_raises_reasoner_error",
    "tests/unit/test_semantic_reasoner.py::TestReasonerCache::test_cache_hit_on_second_call",
)


def have_module(name: str) -> bool:
    """True if ``name`` is importable by *this* interpreter."""
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def run(argv: list[str], *, cwd: Path = ROOT) -> int:
    """Run a command, stream its output, return its exit code."""
    printable = " ".join(argv)
    print(f"\n$ {printable}", flush=True)
    return subprocess.call(argv, cwd=str(cwd), env=CHILD_ENV)


def npm(*args: str) -> int:
    """Run an npm subcommand with the flags CI also uses."""
    npm_exe = shutil.which("npm")
    if npm_exe is None:
        print("ERROR: npm not found on PATH. Node 22+ is required.", file=sys.stderr)
        return 127
    return run([npm_exe, *args], cwd=FRONTEND)


def node_script(script: str) -> int:
    """Run one of the frontend verification harnesses under `node`."""
    node_exe = shutil.which("node")
    if node_exe is None:
        print("ERROR: node not found on PATH. Node 22+ is required.", file=sys.stderr)
        return 127
    return run([node_exe, script], cwd=FRONTEND)


# ---------------------------------------------------------------------------
# Steps.
# ---------------------------------------------------------------------------


def step_lint() -> int:
    """``ruff check`` under the repo's pyproject policy.

    ``pyproject.toml`` sets ``select = ["F", "E", "I", "B"]``,
    ``line-length = 120`` and the excludes, so no flags are re-declared
    here -- the gate cannot drift away from the project config.

    v0.8.37: this also ran ``ruff format --check``, which was red on 66
    files because ``ruff format`` had never been run here. Formatting
    them was tried and reverted, for two reasons worth stating where the
    next person hits it.

    It is churn that hides a security fix: 66 reformatted files in the
    same branch as the audit-chain fix means a reviewer reading what
    changed to the audit log also reads 1400 unrelated lines.

    And it breaks the compliance citations. Every control in the DPIA
    points at a ``file:line``; ``ruff format`` moves lines, so the
    reformat invalidated 29 citations at once and the symbol table went
    red in six places.

    So the policy is explicit rather than aspirational: this project's
    style gate is the linter. If a formatter is adopted it should be a
    commit of its own, after the citations move to something a formatter
    cannot invalidate.
    """
    ruff = [sys.executable, "-m", "ruff"] if have_module("ruff") else None
    if ruff is None:
        exe = shutil.which("ruff")
        if exe is None:
            print(
                "ERROR: ruff is not installed. Install it with:\n"
                "    python -m pip install ruff\n"
                "The gate refuses to skip the lint step.",
                file=sys.stderr,
            )
            return 127
        ruff = [exe]

    return run([*ruff, "check", "."])


def step_unit() -> int:
    """pytest tests/unit, deselecting the llama-cpp-only tests if needed."""
    argv = [sys.executable, "-m", "pytest", "tests/unit", "-q"]
    if not have_module("llama_cpp"):
        print(
            "\n[ci] llama_cpp is not installed -- deselecting "
            f"{len(LLAMA_CPP_TESTS)} LLM tests that cannot mock an absent module.",
        )
        for node_id in LLAMA_CPP_TESTS:
            argv += ["--deselect", node_id]
    return run(argv)


def step_integration() -> int:
    """pytest tests/integration (end-to-end: fixtures, weave, backend)."""
    return run([sys.executable, "-m", "pytest", "tests/integration", "-q"])


def step_frontend() -> int:
    """ESLint + typecheck + production build of the Next.js app.

    ``npm ci`` is *not* run here on purpose: CI installs it explicitly so
    the npm cache (setup-node ``cache: npm``) is actually used, and a
    local developer runs it once by hand.
    """
    rc = npm("run", "lint")
    if rc != 0:
        return rc

    npx = shutil.which("npx")
    if npx is None:
        print("ERROR: npx not found on PATH (Node 22+ required).", file=sys.stderr)
        return 127
    rc = run([npx, "tsc", "--noEmit"], cwd=FRONTEND)
    if rc != 0:
        return rc

    # v0.8.38, reverted: an earlier version of this ran
    # tools/_verify_csp.py here. It went red on the very next run, and the
    # reason is worth keeping. Next.js writes a fresh build-id directory
    # per build (`_7Gu2h-GEmBtkZBDGRf48`, then `ItbBL9UqQDMqQtCxD6R8J`),
    # the inline bootstrap embeds those paths, and so the sha256 values
    # the CSP allows change on every build of the same commit -- measured,
    # two consecutive builds with nothing changed. A *committed* hash file
    # therefore cannot match a fresh build, and checking it here would
    # turn every CI run red.
    #
    # A permanently-red gate is a worse defect than the staleness it was
    # added to catch. The invariant that does hold is that the hashes must
    # match the UI inside the shipped wheel, so the regeneration lives in
    # scripts/build_ui.py, next to the copy that stages it.
    #
    # v0.8.59: the *runtime* half of that check now exists where it can
    # actually hold -- `mesh_silos/launcher.py::_csp_coverage_warning`
    # compares the export it mounts against the policy it loaded, and
    # tests/unit/test_csp_export_match.py asserts both directions.
    if (rc := npm("run", "build")) != 0:
        return rc

    # The two harnesses in frontend/scripts were written, committed and then
    # never run by anything -- `verify-auth.mjs` was failing on `main` because
    # a later change made `startWeave` reject on a 401 and the harness still
    # called it unguarded. Nothing noticed, because nothing executed it. They
    # are cheap (a second each) and they cover the layer the Python suite
    # cannot reach: the shipped TypeScript, evaluated for real.
    for harness in (
        "scripts/verify-auth.mjs",
        "scripts/verify-time.mjs",
        "scripts/verify-evidence.mjs",
    ):
        if (rc := node_script(harness)) != 0:
            return rc

    # v0.8.60: finish by re-staging, because `npm run build` has just written a
    # new build-id into frontend/out and the CSP allow-list still describes the
    # previous one. `mesh_silos/frontend/out` and `mesh_silos/backend/csp_hashes.json` are
    # the pair the *shipped* product uses, and `_resolve_static_dir()` prefers
    # `frontend/out` in a source checkout -- so without this the dev flow
    # (build, then `python -m mesh_silos`) serves an export its own policy does
    # not cover, which is the exact failure `launcher.py::_csp_coverage_warning`
    # now reports. `--stage-only` re-copies the export and regenerates the
    # hashes from it, leaving all three in step.
    return run([sys.executable, str(ROOT / "scripts" / "build_ui.py"), "--stage-only"])


#: The measured floor for the suite's coverage, in percent.
#:
#: It is 83 rather than the 85 `make coverage` used to claim, and the reason is
#: recorded rather than implied. Measured: the suite covers **84 %** of the whole
#: shipped package (9 897 statements, 1 624 missed).
#:
#: 85 is within reach now but not reached: the training path needs a GPU to
#: *finish*, so `qlora.py` (55 %), `merge.py` (17 %) and `hf2gguf.py` (25 %) are
#: as far as CPU-only tests can take them. `.coveragerc` used to exclude three of
#: those four, which read 84.5 %; that exclusion is gone, because all four import
#: cleanly here and are therefore untested rather than untestable.
#:
#: It is a **floor** and a one-way ratchet: it moves up when coverage rises and
#: never down. Lowering it is a change to this constant with a reason, not an edit
#: to a command line. Raised 81 -> 83 in v0.8.67, which is what the ratchet is for.
COVERAGE_MIN = 83


def step_budget() -> int:
    """The written performance budgets, each asserted as a number.

    Four axes, and none of them is a duration in disguise:

    * ``--rows``    — wall time and peak heap per 1 000 rows (streaming);
    * ``--tables``  — registration and weave per 1 000 tables/columns;
    * ``--statements`` — **SQL statements per column** (Phase 0 of
      ``docs/IMPROVEMENT_PLAN.md``). A per-column query returning is invisible
      in a function-level profile and obvious in a count;
    * the API byte budget — **response bytes per route** at a stated scale,
      which is what ``GZipMiddleware`` does *not* fix (it fixes bandwidth, not
      the server-side materialisation or the browser-side parse).

    Each tool exits non-zero when its ceiling is exceeded, so this step is a
    gate rather than a report.
    """
    for argv in (
        ["_measure_weave_budget.py", "--rows", "10000"],
        ["_measure_weave_budget.py", "--tables", "300"],
        ["_measure_weave_budget.py", "--statements", "300"],
        ["_measure_api_budget.py", "--tables", "300"],
        ["_measure_ui_budget.py"],
    ):
        rc = run([sys.executable, str(ROOT / "tools" / argv[0]), *argv[1:]])
        if rc != 0:
            return rc
    return 0


#: Exit code meaning "this step could not check its subject" — deliberately not
#: zero. `step_deps` uses it when the advisory database is unreachable: an
#: air-gapped product must stay verifiable offline, and a gate that makes
#: `make verify` require the network is the wrong gate. Reported as SKIP, never
#: as PASS, so it is never read as safety it did not establish.
SKIPPED = 3


def step_deps() -> int:
    """Known vulnerabilities in the installed dependencies, with an expiry.

    The one standard gate this project did not have. It is deliberately not
    bespoke: ``tools/_audit_deps.py`` runs ``pip-audit`` and fails on any
    finding that is not in a reviewed allowlist — and fails *again* when an
    allowlist entry has not been re-reviewed in 180 days, so an exemption
    cannot quietly become permanent.

    Returns :data:`SKIPPED` when the advisory database cannot be reached. That
    is reported as SKIP rather than PASS, because "I could not check" and "I
    checked and it is fine" are different statements — and it is not a failure,
    because this product runs air-gapped and its verification must work there.
    """
    return run([sys.executable, str(ROOT / "tools" / "_audit_deps.py")])


def step_dockerfile() -> int:
    """Static consistency checks on ``Dockerfile`` and ``docker-compose.yml``.

    There is no Docker daemon here, so the image cannot be built — but the file
    can still be checked against the tree, and that is precisely what was broken
    for two releases: ``COPY backend/ ./backend/`` survived the move of that
    package into ``mesh_silos/backend/``, so every build failed at that line and
    nothing in this repository could tell. See ``tools/_verify_dockerfile.py``.
    """
    return run([sys.executable, str(ROOT / "tools" / "_verify_dockerfile.py")])


def step_docs() -> int:
    """Every ``file:line`` citation, and every quantity, in a living document.

    The claim register and the compliance package had their citations checked;
    ``docs/`` did not, so ``docs/RUNBOOK.md`` accumulated ~13 anchors pointing at
    lines that had moved — a reader following the runbook lands on the wrong
    line and cannot tell. Living documents (runbook, architecture, security,
    engine, performance, user guide) are checked; audits of a named past
    revision are exempt with a stated reason; a new document with citations that
    is in neither set fails, so the decision is forced. See
    ``tools/_verify_doc_citations.py``.

    Since BACK-B3 the same step also runs ``tools/_verify_doc_numbers.py``.
    Citations catch an anchor that moved; they cannot catch a number that stopped
    being true, and four of those were written this session. The two are one
    step because they are one property: *what this document says must be true of
    this tree*.

    Since RELEASE-1 it also runs ``tools/_verify_doc_index.py``, which asks the
    question neither of the other two can: is this document *reachable*? A
    document nobody links is a document nobody reads, and therefore one nobody
    maintains — which is how three audits came to be committed and then left to
    rot while every citation inside them still resolved.

    Since RELEASE-2 it also runs ``tools/_verify_publication.py``, and that is a
    correctness fix rather than a convenience: the tool checks that the version
    agrees across **four** places including ``CITATION.cff``, it did not appear in
    any gate, and the test whose name claims to cover the version checked two of
    the four. A verifier nobody runs is the same artefact as a gate that cannot
    fail — it reads as coverage and provides none.

    Since RELEASE-5 it also runs ``tools/_verify_doc_claims.py``, for the hole the
    other three leave. Citations, numbers and links are all claims **about a
    document**; none of them reads a sentence about **the repository**. Three
    documents ended RELEASE-4 saying ``origin/main`` was one commit behind the tag,
    that a clone got a particular commit, and that publishing took two commands —
    all true when measured, all false the next day because somebody pushed, and no
    gate noticed, because nothing was edited to make them wrong. The claims gate
    compares those sentences with ``git`` and exempts dated documents with a
    reason, exactly as the other two do.
    """
    rc = run([sys.executable, str(ROOT / "tools" / "_verify_doc_citations.py")])
    if rc != 0:
        return rc
    rc = run([sys.executable, str(ROOT / "tools" / "_verify_doc_numbers.py")])
    if rc != 0:
        return rc
    rc = run([sys.executable, str(ROOT / "tools" / "_verify_doc_index.py")])
    if rc != 0:
        return rc
    rc = run([sys.executable, str(ROOT / "tools" / "_verify_doc_claims.py")])
    if rc not in (0, 3):  # 3 = no remote configured; nothing to lie about
        return rc
    return run([sys.executable, str(ROOT / "tools" / "_verify_publication.py")])


def step_coverage() -> int:
    """The whole suite under coverage, gated on :data:`COVERAGE_MIN`.

    ``pytest`` rather than ``unittest discover``: discovery collects TestCase
    classes only, so a module-level ``def test_*`` is invisible to it — which
    is how a percentage over roughly a third of the tests could pass a
    threshold. ``coverage run -m pytest`` needs no ``pytest-cov``.
    """
    if run([sys.executable, "-c", "import coverage"]) != 0:
        print(
            "\n[ci] coverage is not installed.\n"
            "     An uv-managed virtualenv has no pip, so install it with:\n"
            "         uv pip install --python .venv/Scripts/python coverage\n"
            "     (POSIX: uv pip install --python .venv/bin/python coverage)\n",
            file=sys.stderr,
        )
        return 1
    rc = run([
        sys.executable, "-m", "coverage", "run",
        "--source=mesh_silos", "-m", "pytest", "tests", "-q",
    ])
    # **The report runs even when the suite failed**, and that is the fix for a
    # gate that could not be read. Before this, a single red test — including one
    # in a file this band may not edit — returned early, so `coverage report`
    # never ran and the percentage was never printed. A gate whose number
    # disappears exactly when the tree is in trouble is a gate that reports
    # nothing at the moment somebody needs it `[M]`. The exit code still reflects
    # the test failure; the percentage is now always on screen.
    report_rc = run([
        sys.executable, "-m", "coverage", "report",
        f"--fail-under={COVERAGE_MIN}",
    ])
    if rc != 0:
        print("\n[ci] coverage: the suite failed, so the percentage above is over a "
              "partial run and is not a claim about a green tree.\n", file=sys.stderr)
        return rc
    return report_rc


def step_live() -> int:
    """The whole product against **live** database engines (opt-in).

    Runs ``tools/_live_engines_e2e.py``: register -> weave -> decide -> export ->
    verify the artefact set -> uninstall -> measure the residue, against SQLite /
    CSV / Parquet / DuckDB **always** and PostgreSQL / MySQL / MongoDB **when
    reachable**.

    Deliberately **not** part of :data:`ALL_STEPS` (``ci.py all``) and not part of
    ``make verify``: a suite that needs Docker must not turn a machine without it
    red. The tool returns :data:`SKIPPED` when no live server was reachable, and
    this step propagates it, so a machine without servers reports **SKIP** — which
    :func:`report` prints as ``SKIP`` and never as ``PASS``.
    """
    return run([sys.executable, str(ROOT / "tools" / "_live_engines_e2e.py")])


def step_browser() -> int:
    """The four browser journeys, driven over the DevTools protocol (opt-in).

    Runs ``tools/_browser_journeys.py``: sign in, navigate ``/map`` by keyboard,
    type YAML into ``/intake`` and read it back off disk, and decide a pair on
    ``/review``. It is the half ``tools/_smoke_ui.py`` says it cannot do — a
    ``--dump-dom`` render cannot hold a session token, so it never saw a page
    while signed in.

    Deliberately **not** part of :data:`ALL_STEPS` and not part of ``make verify``,
    for the same reason as ``live``: a machine without a browser must not report
    red. The tool returns :data:`SKIPPED` when there is no browser (or no
    ``websockets``), and this step propagates it, so the report prints ``SKIP`` and
    never ``PASS``.
    """
    return run([sys.executable, str(ROOT / "tools" / "_browser_journeys.py")])


STEPS = {
    "lint": step_lint,
    "unit": step_unit,
    "integration": step_integration,
    "frontend": step_frontend,
    "budget": step_budget,
    "deps": step_deps,
    "dockerfile": step_dockerfile,
    "docs": step_docs,
    "coverage": step_coverage,
    "live": step_live,
    "browser": step_browser,
}


def report(results: dict[str, int]) -> None:
    """Print a machine-readable summary; always valid JSON on one line."""
    print("\n--- mesh_silos ci summary ---")
    for name, rc in results.items():
        label = "PASS" if rc == 0 else ("SKIP" if rc == SKIPPED else "FAIL")
        print(f"{label}  {name}  (exit {rc})")
    failed = [n for n, rc in results.items() if rc not in (0, SKIPPED)]
    skipped = [n for n, rc in results.items() if rc == SKIPPED]
    if skipped:
        print(
            f"\nNOTE: {len(skipped)} step(s) could not check their subject: "
            f"{', '.join(skipped)}. That is not a pass."
        )
    print(json.dumps({"steps": results, "failed": failed, "skipped": skipped}))


#: Steps ``all`` runs. ``frontend`` is excluded because it needs Node. The
#: order matters only in that ``coverage`` re-runs the whole suite under the
#: tracer, so it goes last.
ALL_STEPS = ("lint", "unit", "integration", "budget", "deps", "dockerfile", "docs", "coverage")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MESH_SILOS local-first CI gate.")
    parser.add_argument(
        "steps",
        nargs="*",
        choices=[*STEPS, "all"],
        help="steps to run; 'all' = the offline Python steps (the default)",
    )
    parser.add_argument(
        "--keep-going",
        action="store_true",
        help="run every requested step even after one fails",
    )
    args = parser.parse_args(argv)

    selected = list(ALL_STEPS) if not args.steps or "all" in args.steps else args.steps
    results: dict[str, int] = {}
    for name in selected:
        rc = STEPS[name]()
        results[name] = rc
        # A skipped step does not stop the run: it is a statement about the host,
        # not about the code, and the remaining steps are still worth running.
        if rc not in (0, SKIPPED) and not args.keep_going:
            report(results)
            print(f"\n[ci] FAILED at step '{name}' (exit {rc}).", file=sys.stderr)
            return 1

    report(results)
    # The opt-in `live` step surfaces its SKIP as the process exit code when it is
    # the only thing asked for, so `make e2e-live` / `ci.py live` can be read by a
    # script. `all` keeps its rule (a skip is reported, and does not fail the
    # aggregate), so an offline machine still passes `make verify`.
    if selected == ["live"]:
        return results["live"]
    return 1 if any(rc not in (0, SKIPPED) for rc in results.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
