"""The README's headline numbers must be true today, not when it was written.

This session found three classes of documentation defect, all of the same
shape: a number or a capability frozen in prose at the moment it was true.

* the README said the nine route exporters did not exist;
* it said 510 tests when the suite collected 839;
* it said eight workers when ``DEFAULT_WORKERS`` had nine.

Each was found by hand, after the fact. These tests make the hand-check
unnecessary: if the suite grows, or a worker is added, or the version
moves, the README cannot silently keep the old figure.

The rule they enforce is deliberately narrow — do not assert that a
document is *good*, only that the claims this project has already been
burned by are still true.
"""

from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
README = REPO / "README.md"

#: ``pytest tests   # 858 tests collected ...``
_COUNT_IN_README = re.compile(r"#\s*([\d,]+)\s+tests collected")
_COUNT_LINE = re.compile(r"^(\d+) tests collected", re.MULTILINE)


def _collected_test_count() -> int:
    """Ask pytest how many tests it collects, in this tree only.

    Deliberately ``tests`` and not bare ``pytest``: a bare run also walks
    ``out/pkgcheck/sdist_rebuild/`` and reports hundreds of phantom
    collection errors, which is the first thing that misled the audit.
    """
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests", "--collect-only", "-q"],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=300,
    )
    match = _COUNT_LINE.search(proc.stdout)
    if not match:
        raise AssertionError(
            "could not read a test count from pytest --collect-only -q:\n"
            + proc.stdout[-2000:]
        )
    return int(match.group(1))


class TestReadmeNumbers(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = README.read_text(encoding="utf-8")

    def test_stated_test_count_matches_reality(self):
        # v0.8.38: the number is a property of a *default* install. With
        # the optional warehouse drivers present, several modules
        # `importorskip` at module level and are not collected at all --
        # 1331 inside the Docker image against 1343 on the host -- so the
        # claim is compared only where the claim is well defined. Skipping
        # with a reason beats loosening the comparison to a tolerance,
        # which would hide a genuine off-by-one on the default install.
        for module, extra in (
            ("snowflake", "snowflake"),
            ("google.cloud.bigquery", "bigquery"),
            ("databricks", "databricks"),
        ):
            try:
                __import__(module)
            except Exception:  # noqa: BLE001
                continue
            self.skipTest(
                f"optional driver {extra} is installed; module-level "
                f"importorskip changes what is collected, so the README's "
                f"count no longer describes this environment"
            )

        match = _COUNT_IN_README.search(self.text)
        self.assertIsNotNone(
            match,
            msg="README no longer states a test count; if you removed the claim, "
            "delete this test too, but do not let the number drift silently",
        )
        stated = int(match.group(1).replace(",", ""))
        actual = _collected_test_count()
        self.assertEqual(
            stated,
            actual,
            msg=(
                f"README claims {stated} tests; `pytest tests --collect-only -q` "
                f"collects {actual}. Fix the number or fix the claim."
            ),
        )

    def test_worker_count_matches_default_workers(self):
        from mesh_silos.matching.workers.pipeline import DEFAULT_WORKERS

        n = len(DEFAULT_WORKERS)
        self.assertTrue(
            re.search(rf"\b{_number_word(n)} workers\b", self.text),
            msg=(
                f"README does not say '{_number_word(n)} workers' where "
                f"DEFAULT_WORKERS has {n}. A reader counting the worker table "
                f"in the README must get the same answer as the code."
            ),
        )

    def test_version_is_coherent_across_the_four_places_it_lives(self):
        """Four places, and the name used to claim three while checking two.

        RELEASE-1 found four and RELEASE-2 closed the gap rather than moving
        the name: ``mesh_silos.__version__``, ``pyproject.toml``,
        ``CITATION.cff`` and the CLI line the README publishes as **measured
        output**. The fourth is the one a reader copies into a bug report, so a
        drift there is visible from outside the repository.

        A previous version of this method asserted only the first two under a
        name that promised three — the defect A1-5 records one layer down, in a
        gate whose name described coverage it did not have.
        """
        import mesh_silos

        pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        declared = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.MULTILINE)
        self.assertIsNotNone(declared, msg="pyproject.toml declares no version")

        citation = (REPO / "CITATION.cff").read_text(encoding="utf-8")
        cited = re.search(r"^version:\s*(\S+)\s*$", citation, re.MULTILINE)
        self.assertIsNotNone(cited, msg="CITATION.cff declares no version")

        cli_line = re.search(r"`mesh_silos (\d+\.\d+\.\d+)`", self.text)
        self.assertIsNotNone(
            cli_line,
            msg="README no longer pins the CLI's --version output; if the claim "
            "was removed, narrow this test rather than leaving it pretending",
        )

        places = (
            ("mesh_silos.__version__", mesh_silos.__version__),
            ("pyproject.toml", declared.group(1)),
            ("CITATION.cff", cited.group(1)),
            ("README.md's CLI line", cli_line.group(1)),
        )
        for label, value in places:
            self.assertEqual(
                value,
                mesh_silos.__version__,
                msg=f"{label} says {value!r} but mesh_silos.__version__ is "
                f"{mesh_silos.__version__!r}; the installed package, the "
                f"citation and the documented output would disagree",
            )

    def test_readme_does_not_deny_a_shipped_capability(self):
        """The specific denial that shipped for months and was pure fiction."""
        lower = self.text.lower()
        for denial in (
            "route exporters do not exist",
            "no `frameworkworker`",
            "exporters are a stub",
        ):
            self.assertNotIn(
                denial,
                lower,
                msg=f"README still denies a shipped capability: {denial!r}",
            )


def _number_word(n: int) -> str:
    words = {
        1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
        6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten",
    }
    return words.get(n, str(n))


if __name__ == "__main__":
    unittest.main()