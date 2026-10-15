"""Stdlib-only test runner for silos.

Why no pytest? ``MASTER_PROMPT.md`` §16 says ``make verify`` must pass
with a Python 3.11+ interpreter and no ``pip install``. So the default
test entry point can fall back to the standard library.

**It is a fallback, not an equal.** ``unittest`` collects ``TestCase``
classes only, so a module-level ``def test_*`` or anything using
``@pytest.mark.parametrize`` is invisible to it. Measured on v0.8.15:
this runner collected 650 tests where pytest collects 942 -- it missed
roughly a third of the suite while printing a tidy "OK".

So as of v0.8.16:

* if pytest is importable, this hands the run straight to it. A
  maintainer with the dev extra never gets a quieter suite than CI runs.
* if pytest is absent, it runs the collectable subset and says, on
  stderr, how many files it could not see. Silence would have been the
  dangerous outcome.

``Dockerfile`` builds with ``.[all]``, which does **not** include pytest,
so the image build exercises the subset by design. It installs the dev
extra to run the real suite -- see the builder stage.

Usage::

    python scripts/run_tests.py                    # pytest if present
    python scripts/run_tests.py --no-pytest        # force the stdlib subset
    python scripts/run_tests.py --pattern test_ctype
    python scripts/run_tests.py -v
"""

from __future__ import annotations

import argparse
import os
import sys
import unittest
from pathlib import Path

# Tests run with network access permitted for the test process itself
# (pyarrow / sqlite drivers may touch sockets internally). The CLI's
# air-gap guard is re-applied in the dedicated test for it.
#
# v0.8.18: this used to set a misspelled variant of the hatch. The
# canonical guard never read it, so the line was a no-op that looked like
# it opened a hatch -- and a no-op that looks like an opt-out is worse than
# no line at all.
#
# v0.8.62: the fix is a wildcard rather than a corrected spelling. Naming
# the one retired spelling that happened to exist would guard this against
# a memory; cancelling *every* `<something>_ALLOW_NETWORK` that is not the
# canonical one guards it against the next spelling too. Setting the
# canonical ``MESH_ALLOW_NETWORK=1`` would disable the guard for the whole
# run and ``tests/unit/test_air_gap.py`` asserts that it is installed.
# Individual tests that need a socket set it themselves.
for _retired in [
    k for k in os.environ
    if k.endswith("_ALLOW_NETWORK") and k != "MESH_ALLOW_NETWORK"
]:
    os.environ.pop(_retired, None)


ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"

# Ensure project root is on sys.path so ``import mesh_silos`` and
# ``import tests.unit.test_core`` resolve cleanly during discovery.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def discover(start_dir: Path, pattern: str) -> unittest.TestSuite:
    loader = unittest.TestLoader()
    return loader.discover(
        start_dir=str(start_dir),
        pattern=f"*{pattern}*.py",
        top_level_dir=str(ROOT),
    )


def _pytest_only_files(start_dir: Path) -> tuple[int, int]:
    """Count test files ``unittest`` discovery cannot see.

    ``unittest`` collects ``TestCase`` classes only. A module-level
    ``def test_...`` or anything using ``@pytest.mark.parametrize`` is
    invisible to it -- and this runner used to claim the opposite in its
    own docstring, which is how ``docker build`` ended up verifying 650 of
    the suite while looking thorough.

    Returns ``(skipped_files, total_files)``.
    """
    import ast

    skipped = 0
    total = 0
    for path in sorted(start_dir.rglob("test_*.py")):
        total += 1
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover - a broken file fails below
            skipped += 1
            continue
        has_testcase = any(
            isinstance(node, ast.ClassDef)
            and any(
                isinstance(b, ast.Name) and b.id.endswith("TestCase")
                for b in node.bases
            )
            for node in tree.body
        )
        bare_functions = any(
            isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
            for node in tree.body
        )
        uses_pytest = "pytest" in path.read_text(encoding="utf-8")
        if bare_functions or (uses_pytest and not has_testcase):
            skipped += 1
    return skipped, total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pattern", default="test_", help="Test filename pattern.")
    parser.add_argument("--dir", default="tests", help="Tests directory (relative to project root).")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument(
        "--no-pytest",
        action="store_true",
        help="Do not hand over to pytest even when it is importable.",
    )
    args = parser.parse_args(argv)

    # Prefer pytest when it is installed. It is declared in the `dev`
    # extra; a maintainer who has it should never get a quieter suite
    # than the one CI runs.
    if not args.no_pytest:
        try:
            import pytest  # noqa: F401
        except ImportError:
            pass
        else:
            import pytest as _pytest

            return _pytest.main([args.dir, "-q"])

    start_dir = (ROOT / args.dir).resolve()
    suite = discover(start_dir, args.pattern)

    skipped, total = _pytest_only_files(start_dir)
    if skipped:
        sys.stderr.write(
            f"\n[run_tests] NOTE: unittest discovery cannot see {skipped} of {total} "
            f"test file(s) -- module-level `def test_*` and @pytest.mark.parametrize "
            f"are invisible to it. This run is NOT the full suite.\n"
            f"[run_tests]       Install the dev extra (pip install -e '.[dev]') and use "
            f"pytest for the real number.\n"
        )

    runner = unittest.TextTestRunner(verbosity=2 if args.verbose else 1)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
