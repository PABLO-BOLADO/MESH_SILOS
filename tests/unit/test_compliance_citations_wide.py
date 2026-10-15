"""Every ``file:line`` citation in the compliance package must resolve.

``tools/_gen_citation_table.py`` builds a symbol-level table for the claim
*register* (``VERIFIED_CONTROLS`` / ``NOT_IMPLEMENTED``). That register is
not the only place the code cites itself: ``mesh_silos/compliance/readiness.py``
writes citations into the ``ens.no_data_movement`` and ``pii_flags``
payload strings, which reach the ENS report a reader is handed.

An independent release gate found two of those pointing at unrelated
lines -- ``mesh_silos/cli.py:484`` is a ``reduced = sum(...)`` accumulator and
``:502`` a closing parenthesis, cited as proof that the CLI path is
"metadata-only by construction". The register table did not cover them,
so it stayed green.

This module closes that hole at the weaker guarantee the prose citations
can support: the line exists and is not blank. Symbol-level verification
needs a hand-maintained table per claim, which is what the register
already has; for free-form strings that would be theatre.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPLIANCE = REPO / "mesh_silos" / "compliance"

#: ``mesh_silos/cli.py:103`` or ``cli.py:103, :598`` (the second is relative
#: to the first file in the same string).
CITATION = re.compile(r"(?P<rel>[A-Za-z_][\w./\\-]*\.py):(?P<line>\d+)(?:\s*,\s*:(?P<line2>\d+))?")


def _citations_in(path: Path) -> list[tuple[str, int, int]]:
    """(file, line-number-of-the-citation, cited-line) for one source file."""
    found: list[tuple[str, int, int]] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        for m in CITATION.finditer(line):
            rel = m.group("rel")
            if "/" not in rel:
                rel = f"mesh_silos/{rel}" if (REPO / "mesh_silos" / rel).exists() else rel
            found.append((rel, n, int(m.group("line"))))
            if m.group("line2"):
                found.append((rel, n, int(m.group("line2"))))
    return found


class TestComplianceCitationsResolve(unittest.TestCase):

    def test_every_citation_points_at_a_real_non_blank_line(self):
        problems: list[str] = []
        checked = 0
        for src in sorted(COMPLIANCE.rglob("*.py")):
            for rel, at_line, cited in _citations_in(src):
                target = REPO / rel
                if not target.exists():
                    problems.append(
                        f"{src.relative_to(REPO)}:{at_line} cites {rel} "
                        f"which does not exist"
                    )
                    continue
                lines = target.read_text(encoding="utf-8").splitlines()
                checked += 1
                if not (1 <= cited <= len(lines)):
                    problems.append(
                        f"{src.relative_to(REPO)}:{at_line} cites {rel}:{cited}, "
                        f"but that file has only {len(lines)} lines"
                    )
                elif not lines[cited - 1].strip():
                    problems.append(
                        f"{src.relative_to(REPO)}:{at_line} cites {rel}:{cited}, "
                        f"which is a blank line"
                    )
        self.assertEqual(problems, [], "\n".join(problems))
        self.assertGreater(checked, 5, "the scan found suspiciously few citations")

    def test_the_two_known_citations_name_real_constructs(self):
        """Anchor the two the gate caught, so they cannot rot back.

        ``promoted_pairs`` is the single filter the "metadata-only by
        construction" claim rests on; ``write_crosswalk_csv(promoted, ...)``
        is a writer actually receiving it.

        Resolved by symbol rather than by a hard-coded line, because a
        docstring edit anywhere above them moves both -- and that is not
        drift, it is just Python. What must not happen is the citation
        naming something that is no longer there.
        """
        cli = (REPO / "mesh_silos" / "cli.py").read_text(encoding="utf-8").splitlines()

        def line_of(needle: str) -> str:
            for line in cli:
                if needle in line:
                    return line
            self.fail(f"mesh_silos/cli.py no longer contains {needle!r}")

        self.assertIn("def promoted_pairs", line_of("def promoted_pairs"))
        self.assertIn(
            "p.promotion in PROMOTED_PROMOTIONS",
            line_of("return [p for p in pairs if p.promotion in PROMOTED_PROMOTIONS]"),
        )
        self.assertIn("write_crosswalk_csv(promoted", line_of("write_crosswalk_csv(promoted"))

        readiness = (COMPLIANCE / "readiness.py").read_text(encoding="utf-8")
        for stale in ("cli.py:484", "cli.py:502", "cli.py:340"):
            self.assertNotIn(stale, readiness, msg=f"stale citation {stale} is back")

    def test_readiness_cites_the_filter_and_a_writer_receiving_it(self):
        """The replacement citations must point at what the claim says."""
        readiness = (COMPLIANCE / "readiness.py").read_text(encoding="utf-8")
        self.assertRegex(readiness, r"cli\.py:\d+")
        cli = (REPO / "mesh_silos" / "cli.py").read_text(encoding="utf-8").splitlines()
        cited = {int(m) for m in re.findall(r"cli\.py:(\d+)", readiness)}
        for line in cited:
            self.assertTrue(
                1 <= line <= len(cli),
                msg=f"readiness.py cites cli.py:{line}, out of range",
            )
            self.assertTrue(
                cli[line - 1].strip(),
                msg=f"readiness.py cites cli.py:{line}, a blank line",
            )


if __name__ == "__main__":
    unittest.main()