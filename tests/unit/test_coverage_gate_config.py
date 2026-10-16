"""Pin the coverage gate's configuration so it cannot go inert again.

Written because it did. ``.coveragerc`` shipped an ``omit`` list whose every path
was prefixed ``silos/`` — the package name from before v0.8.62 renamed it to
``mesh_silos`` — so coverage matched nothing and **not one exclusion applied**,
for the whole life of the rename. Nothing noticed, because an exclusion list that
does nothing looks exactly like an exclusion list that works.

The same file also carried ``fail_under = 85``, a second copy of a threshold that
also lives in ``COVERAGE_MIN`` in the ``Makefile`` and in ``tools/ci.py``. With the
exclusions the file *intended* the figure is 84.5 %, so that 85 was unreachable —
and because nothing invoked the target holding it, it never failed either. One
number in three places, two of them inert.

These tests are cheap and they assert the three properties that defect violated:

1. the effective coverage config declares **no exclusions and no threshold**;
2. there is **exactly one** threshold, written in both places tools read it, and
   the two agree;
3. the threshold is a **one-way ratchet** — it may be raised, never lowered below
   the value this test records, so drifting it downwards is a test change with a
   diff, not a quiet edit.
"""

from __future__ import annotations

import configparser
import re
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_COVERAGERC = _REPO_ROOT / ".coveragerc"
_MAKEFILE = _REPO_ROOT / "Makefile"
_CI = _REPO_ROOT / "tools" / "ci.py"

#: The floor recorded when the coverage gate was wired in (Phase 0 of
#: ``docs/IMPROVEMENT_PLAN.md``), re-measured after ``.coveragerc`` was fixed.
#: ``test_the_ratchet_has_not_been_loosened`` fails if either copy is lowered
#: below it. Raising both copies together is the intended way to move it.
_RECORDED_FLOOR = 81


def _coveragerc() -> configparser.ConfigParser:
    parser = configparser.ConfigParser()
    assert _COVERAGERC.is_file(), f"{_COVERAGERC} must exist"
    parser.read(_COVERAGERC, encoding="utf-8")
    return parser


def test_the_effective_coverage_config_excludes_nothing() -> None:
    """No ``omit``, in any section, with any content.

    Not "the omit paths must be spelled correctly" — that is the repair that was
    rejected. Every module under ``mesh_silos/`` imports cleanly in this
    environment, including the torch-dependent ones, so they are *untested*
    rather than *untestable*, and excluding testable code raises the coverage
    figure without adding an assertion. ``docs/PERFORMANCE.md`` and
    ``docs/PRODUCT_AUDIT.md`` both quote 82 % with those files counted; this test
    is what keeps that statement true.
    """
    parser = _coveragerc()
    offenders = [
        f"[{section}] omit = {parser.get(section, 'omit').strip()[1:80]}..."
        for section in parser.sections()
        if parser.has_option(section, "omit") and parser.get(section, "omit").strip()
    ]
    assert not offenders, (
        "coverage must measure the whole shipped package; these sections exclude "
        f"paths: {offenders}. See the header of .coveragerc for why."
    )


def test_the_effective_coverage_config_declares_no_threshold() -> None:
    """``fail_under`` belongs in exactly one place, and it is not this file.

    A threshold written here is a second copy that ``make coverage`` — which
    passes ``--fail-under=`` explicitly — silently overrides. That is precisely
    how an unreachable 85 survived in this repository.
    """
    parser = _coveragerc()
    for section in parser.sections():
        assert not parser.has_option(section, "fail_under"), (
            f".coveragerc's [{section}] sets fail_under; the threshold belongs in "
            "COVERAGE_MIN only (.coveragerc header explains the defect)"
        )


def _min_from_makefile() -> int:
    text = _MAKEFILE.read_text(encoding="utf-8")
    match = re.search(r"^COVERAGE_MIN\s*\?=\s*(\d+)\s*$", text, re.MULTILINE)
    assert match, "Makefile must define `COVERAGE_MIN ?= <int>`"
    return int(match.group(1))


def _min_from_ci() -> int:
    text = _CI.read_text(encoding="utf-8")
    match = re.search(r"^COVERAGE_MIN\s*=\s*(\d+)\s*$", text, re.MULTILINE)
    assert match, "tools/ci.py must define `COVERAGE_MIN = <int>`"
    return int(match.group(1))


def test_both_copies_of_the_threshold_agree() -> None:
    """``make verify`` and ``python tools/ci.py all`` must enforce the same floor.

    They are separate entry points — the Makefile for humans, ``ci.py`` for
    automation — and a floor that differs between them means one of the two is
    not gating what it claims to.
    """
    makefile, ci = _min_from_makefile(), _min_from_ci()
    assert makefile == ci, (
        f"COVERAGE_MIN disagrees: Makefile says {makefile}, tools/ci.py says {ci}"
    )


def test_the_ratchet_has_not_been_loosened() -> None:
    """The floor only moves up.

    Lowering it is a deliberate act with a reason, and the reason has to live in
    ``.coveragerc``/the constant's comment rather than in a commit nobody reads.
    If coverage genuinely fell — a delete, a new module with no tests — the fix is
    tests, or the reason is written down *and* this constant is edited, which is a
    visible diff. Silence is what this test removes.
    """
    for label, value in (("Makefile", _min_from_makefile()), ("tools/ci.py", _min_from_ci())):
        assert value >= _RECORDED_FLOOR, (
            f"{label} lowered the coverage floor to {value}, below the recorded "
            f"{_RECORDED_FLOOR}. Raise coverage instead, or change this test on "
            "purpose with the reason recorded."
        )


def test_the_gate_is_actually_wired_into_both_entry_points() -> None:
    """A floor is only a floor if something runs it.

    The 85 this repository used to carry was in a ``make`` target that neither
    ``make verify`` nor ``tools/ci.py`` invoked, which is why nobody ever saw it
    fail. Both entry points are asserted here for that reason.
    """
    makefile = _MAKEFILE.read_text(encoding="utf-8")
    verify = re.search(r"^verify:.*$", makefile, re.MULTILINE)
    assert verify, "Makefile must have a `verify:` target"
    assert "coverage" in verify.group(0).split(), (
        f"`make verify` does not run coverage: {verify.group(0)!r}"
    )

    ci_text = _CI.read_text(encoding="utf-8")
    steps = re.search(r"^ALL_STEPS\s*=\s*\((.*?)\)\s*$", ci_text, re.MULTILINE)
    assert steps, "tools/ci.py must define ALL_STEPS"
    names = re.findall(r'"([a-z-]+)"', steps.group(1))
    assert "coverage" in names, f"ci.py's ALL_STEPS omits coverage: {names}"

    # `make verify` delegates coverage to a target of that name.
    assert re.search(r"^coverage:", makefile, re.MULTILINE), (
        "the Makefile must define a `coverage` target for `verify` to call"
    )


def test_coverage_runs_the_whole_suite_not_a_subset() -> None:
    """The measured number must be the number the suite produces.

    ``step_coverage`` in ``tools/ci.py`` runs ``coverage run --source=mesh_silos
    -m pytest tests``. Two things are load-bearing: the source is the whole
    package (so `/api/*` and the entry points are in the denominator) and the
    path is ``tests`` (so the unit and integration suites are both in it). Either
    one narrowing would raise the figure without adding a test.
    """
    text = _CI.read_text(encoding="utf-8")
    body = re.search(r"def step_coverage\(\) -> int:.*?(?=\ndef )", text, re.DOTALL)
    assert body, "tools/ci.py must define step_coverage()"
    source = body.group(0)
    assert "--source=mesh_silos" in source, "coverage must cover the whole package"
    assert '"tests"' in source or "'tests'" in source, "coverage must run the tests/ tree"
    assert "--fail-under=COVERAGE_MIN" in source or "f\"--fail-under={COVERAGE_MIN}\"" in source


@pytest.mark.parametrize("path", [".coveragerc", "Makefile", "tools/ci.py"])
def test_the_config_files_are_tracked_by_git(path: str) -> None:
    """These files are the gate; an untracked gate is not one."""
    from subprocess import run

    result = run(
        ["git", "ls-files", "--error-unmatch", path],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"{path} is not tracked by git: {result.stderr.strip()}"
