"""Stdlib-only test runner for silomap.

Why no pytest? ``MASTER_PROMPT.md`` §16 says ``make verify`` must pass
with a Python 3.11+ interpreter and no ``pip install``. So our
default test entry point uses only the standard library. We still
support ``pytest`` for developers who have it installed — every test
file is a normal ``unittest.TestCase``.

Usage::

    python scripts/run_tests.py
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
os.environ.setdefault("SILOMAP_ALLOW_NETWORK", "1")


ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"

# Ensure project root is on sys.path so ``import silomap`` and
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pattern", default="test_", help="Test filename pattern.")
    parser.add_argument("--dir", default="tests", help="Tests directory (relative to project root).")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    start_dir = (ROOT / args.dir).resolve()
    suite = discover(start_dir, args.pattern)

    runner = unittest.TextTestRunner(verbosity=2 if args.verbose else 1)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))